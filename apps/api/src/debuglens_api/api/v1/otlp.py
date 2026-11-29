"""OpenTelemetry log ingestion over OTLP/HTTP (ADR-018).

``POST /api/v1/otlp/v1/logs`` accepts the export requests of OpenTelemetry
SDKs and Collectors: point an OTLP/HTTP log exporter at
``http://<api>/api/v1/otlp`` (exporters append ``/v1/logs``) and send the
device token as ``Authorization: Bearer <token>``. Each log record becomes a
log event of the authenticated device, stored, evaluated by the rules, and
correlated like the events of ``POST /api/v1/events``.

Requests and answers follow the OTLP/HTTP specification: binary Protobuf
(``application/x-protobuf``) or JSON (``application/json``), optionally
compressed with gzip or deflate. Records that cannot be stored are reported in
a partial success; errors answer with a ``google.rpc.Status`` in the request's
encoding. Record content is never logged.
"""

import hashlib
import logging
import zlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials

from debuglens import Event
from debuglens_api.activity import Channel, IngestionActivity
from debuglens_api.api.v1.dependencies import store_of, store_unavailable
from debuglens_api.api.v1.events import (
    authenticated_device,
    device_token,
    enforce_rate_limit,
    read_bounded_body,
)
from debuglens_api.otlp import json_format, protobuf
from debuglens_api.otlp.mapping import (
    MappedRecord,
    RejectedRecord,
    map_request,
    summarize_rejections,
)
from debuglens_api.otlp.model import (
    MAX_BODY_BYTES,
    MAX_LOG_RECORDS,
    MAX_VALUES,
    LogsRequest,
    OtlpDecodeError,
    OtlpLimitError,
)
from debuglens_api.storage.base import StoreError, StoreOutcome

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/otlp", tags=["opentelemetry"])

LOGS_PATH: Final = "/api/v1/otlp/v1/logs"

_BAD_REQUEST: Final = 400
_UNAUTHORIZED: Final = 401
_TOO_LARGE: Final = 413
_UNSUPPORTED_MEDIA_TYPE: Final = 415
_TOO_MANY_REQUESTS: Final = 429
_UNAVAILABLE: Final = 503


@dataclass(frozen=True, slots=True)
class _Codec:
    """One OTLP/HTTP encoding: how requests are read and answers written."""

    name: str
    media_type: str
    decode: Callable[[bytes], LogsRequest]
    encode_response: Callable[[int, str], bytes]
    encode_status: Callable[[int, str], bytes]


_PROTOBUF: Final = _Codec(
    "protobuf",
    protobuf.MEDIA_TYPE,
    protobuf.decode_logs_request,
    protobuf.encode_export_response,
    protobuf.encode_status,
)
_JSON: Final = _Codec(
    "json",
    json_format.MEDIA_TYPE,
    json_format.decode_logs_request,
    json_format.encode_export_response,
    json_format.encode_status,
)
_CODECS: Final = {
    "application/x-protobuf": _PROTOBUF,
    "application/protobuf": _PROTOBUF,
    "application/json": _JSON,
}

_WINDOW_BITS: Final = {"gzip": 16 + zlib.MAX_WBITS, "deflate": zlib.MAX_WBITS}
_IDENTITY: Final = frozenset({"", "identity"})

# google.rpc.Code of each HTTP status this endpoint answers with.
_STATUS_CODES: Final = {
    _BAD_REQUEST: 3,  # INVALID_ARGUMENT
    _UNAUTHORIZED: 16,  # UNAUTHENTICATED
    _TOO_LARGE: 8,  # RESOURCE_EXHAUSTED
    _UNSUPPORTED_MEDIA_TYPE: 3,  # INVALID_ARGUMENT
    _TOO_MANY_REQUESTS: 8,  # RESOURCE_EXHAUSTED
    _UNAVAILABLE: 14,  # UNAVAILABLE
}
_UNKNOWN_STATUS_CODE: Final = 2

_TOO_LARGE_MESSAGE: Final = (
    f"An OTLP request must not exceed {MAX_BODY_BYTES} bytes, compressed or not."
)
_CONFLICT_REASON: Final = "a different log record with the same id is already stored"

_STATUS_SCHEMA: Final = {
    "type": "object",
    "description": "A google.rpc.Status, in the encoding of the request.",
    "properties": {"code": {"type": "integer"}, "message": {"type": "string"}},
}
_PROTOBUF_CONTENT: Final = {"schema": {"type": "string", "format": "binary"}}


def _error(description: str) -> dict[str, object]:
    return {
        "description": description,
        "content": {
            "application/x-protobuf": _PROTOBUF_CONTENT,
            "application/json": {"schema": _STATUS_SCHEMA},
        },
    }


@router.post(
    "/v1/logs",
    summary="Store OpenTelemetry log records sent by a device (OTLP/HTTP)",
    response_class=Response,
    responses={
        200: {
            "description": (
                "The request was processed: an ExportLogsServiceResponse, empty when every "
                "record was stored and with partial_success when some were rejected."
            ),
            "content": {
                "application/x-protobuf": _PROTOBUF_CONTENT,
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "partialSuccess": {
                                "type": "object",
                                "properties": {
                                    "rejectedLogRecords": {"type": "string"},
                                    "errorMessage": {"type": "string"},
                                },
                            }
                        },
                    },
                    "example": {},
                },
            },
        },
        _BAD_REQUEST: _error("The body is not a valid OTLP logs export request."),
        _UNAUTHORIZED: _error("The device token is missing, invalid, rotated, or revoked."),
        _TOO_LARGE: _error(
            f"The body exceeds {MAX_BODY_BYTES} bytes, compressed or not, or holds more than "
            f"{MAX_LOG_RECORDS} log records or {MAX_VALUES} attributes and values."
        ),
        _UNSUPPORTED_MEDIA_TYPE: _error(
            "The body is neither application/x-protobuf nor application/json, or its "
            "Content-Encoding is neither gzip nor deflate."
        ),
        _TOO_MANY_REQUESTS: _error("The device exceeded its rate limit; see Retry-After."),
        _UNAVAILABLE: _error("The event store is unavailable; retry later."),
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": (
                "An OTLP ExportLogsServiceRequest "
                "(opentelemetry/proto/collector/logs/v1/logs_service.proto), at most "
                f"{MAX_BODY_BYTES} bytes and {MAX_LOG_RECORDS} log records. A resource's "
                "device.id attribute, when present, must be the authenticated device."
            ),
            "content": {
                "application/x-protobuf": _PROTOBUF_CONTENT,
                "application/json": {
                    "schema": {"type": "object"},
                    "example": {
                        "resourceLogs": [
                            {
                                "resource": {
                                    "attributes": [
                                        {
                                            "key": "service.name",
                                            "value": {"stringValue": "telemetry-uplink"},
                                        }
                                    ]
                                },
                                "scopeLogs": [
                                    {
                                        "scope": {"name": "app.mqtt"},
                                        "logRecords": [
                                            {
                                                "timeUnixNano": "1795515362004000000",
                                                "severityNumber": 13,
                                                "severityText": "WARN",
                                                "body": {
                                                    "stringValue": (
                                                        "MQTT connection lost; reconnecting in 5 s"
                                                    )
                                                },
                                            }
                                        ],
                                    }
                                ],
                            }
                        ]
                    },
                },
            },
        }
    },
)
async def export_logs(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(device_token)],
) -> Response:
    """Store the log records of an OTLP export request from the authenticated device.

    Each record becomes a log event (ADR-018). Event ids derive from the
    request's content, so a retried request is stored once. Records that
    cannot be stored are counted in the response's partial success.
    """
    codec = _CODECS.get(_media_type(request))
    answer = _JSON if codec is None else codec
    try:
        device = await authenticated_device(request, credentials)
        enforce_rate_limit(request, device)
        codec = _supported(codec)
        window_bits = _window_bits(request)
        body = await read_bounded_body(request, MAX_BODY_BYTES, _TOO_LARGE_MESSAGE)
        received_at = datetime.now(UTC)
        mapped = await run_in_threadpool(
            _read, codec, body, window_bits, device.device_id, received_at
        )
        events = [item for item in mapped if isinstance(item, Event)]
        outcomes: list[StoreOutcome] = []
        if events:
            try:
                outcomes = await run_in_threadpool(
                    store_of(request).store_events, device.device_id, events, received_at
                )
            except StoreError as error:
                raise store_unavailable(error) from error
    except HTTPException as error:
        if error.status_code in (_BAD_REQUEST, _TOO_LARGE, _UNSUPPORTED_MEDIA_TYPE):
            logger.info("otlp export refused", extra={"status": error.status_code})
        return _status_response(answer, error)

    counts = Counter(outcomes)
    activity: IngestionActivity = request.app.state.activity
    activity.record(
        Channel.OTLP,
        device.device_id,
        counts[StoreOutcome.STORED] + counts[StoreOutcome.DUPLICATE],
        received_at,
    )
    reasons = [item.reason for item in mapped if isinstance(item, RejectedRecord)]
    reasons += [_CONFLICT_REASON] * counts[StoreOutcome.CONFLICT]
    rejected = len(reasons)
    logger.info(
        "otlp logs ingested",
        extra={
            "device_id": device.device_id,
            "encoding": codec.name,
            "records": len(mapped),
            "stored": counts[StoreOutcome.STORED],
            "duplicate": counts[StoreOutcome.DUPLICATE],
            "rejected": rejected,
        },
    )
    return Response(
        content=codec.encode_response(rejected, summarize_rejections(reasons)),
        media_type=codec.media_type,
    )


def _media_type(request: Request) -> str:
    return request.headers.get("content-type", "").split(";", 1)[0].strip().lower()


def _supported(codec: _Codec | None) -> _Codec:
    if codec is None:
        raise HTTPException(
            _UNSUPPORTED_MEDIA_TYPE, "Send OTLP as application/x-protobuf or application/json."
        )
    return codec


def _window_bits(request: Request) -> int | None:
    """The zlib window bits for the request's Content-Encoding; None for none."""
    encoding = request.headers.get("content-encoding", "").strip().lower()
    if encoding in _IDENTITY:
        return None
    if encoding not in _WINDOW_BITS:
        raise HTTPException(
            _UNSUPPORTED_MEDIA_TYPE,
            "Compress OTLP requests with gzip or deflate, or not at all.",
        )
    return _WINDOW_BITS[encoding]


def _read(
    codec: _Codec,
    body: bytes,
    window_bits: int | None,
    device_id: str,
    received_at: datetime,
) -> list[MappedRecord]:
    """Decompress, decode, and map a request body (in a worker thread)."""
    data = body if window_bits is None else _decompress(body, window_bits)
    try:
        decoded = codec.decode(data)
    except OtlpLimitError as error:
        raise HTTPException(_TOO_LARGE, f"The request is too large: {error}.") from None
    except OtlpDecodeError as error:
        raise HTTPException(
            _BAD_REQUEST, f"The body is not a valid OTLP logs request: {error}."
        ) from None
    return map_request(
        decoded,
        device_id=device_id,
        request_digest=hashlib.sha256(data).digest(),
        received_at=received_at,
    )


def _decompress(body: bytes, window_bits: int) -> bytes:
    """Decompress at most :data:`MAX_BODY_BYTES`, refusing anything larger."""
    decompressor = zlib.decompressobj(window_bits)
    try:
        data = decompressor.decompress(body, MAX_BODY_BYTES + 1)
    except zlib.error:
        raise HTTPException(_BAD_REQUEST, "The compressed body cannot be decompressed.") from None
    if len(data) > MAX_BODY_BYTES or decompressor.unconsumed_tail:
        raise HTTPException(_TOO_LARGE, _TOO_LARGE_MESSAGE)
    if not decompressor.eof:
        raise HTTPException(_BAD_REQUEST, "The compressed body is incomplete.")
    if decompressor.unused_data:
        raise HTTPException(_BAD_REQUEST, "The body continues after its compressed data.")
    return data


def _status_response(codec: _Codec, error: HTTPException) -> Response:
    message = str(error.detail)
    code = _STATUS_CODES.get(error.status_code, _UNKNOWN_STATUS_CODE)
    return Response(
        content=codec.encode_status(code, message),
        status_code=error.status_code,
        media_type=codec.media_type,
        headers=error.headers,
    )
