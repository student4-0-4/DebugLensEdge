"""Sending event batches to the DebugLens API over HTTP (standard library only)."""

import ipaddress
import json
import re
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, NoReturn
from urllib.parse import urlsplit
from uuid import UUID

from debuglens._batch import encode_batch
from debuglens._errors import ValidationIssue
from debuglens._events import Event
from debuglens._version import __version__

INGEST_PATH: Final = "/api/v1/events"
"""Path of the ingestion endpoint, relative to the API base URL."""

_MAX_RESPONSE_BYTES: Final = 4 * 1024 * 1024
_USER_AGENT: Final = f"debuglens-python/{__version__}"
_PRODUCT: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}/[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
_SERVER_ERROR: Final = 500
_TOO_MANY_REQUESTS: Final = 429
_REDIRECTION: Final = range(300, 400)
_CONFIGURATION_STATUSES: Final = frozenset({401, 403, 404, 405, 415})


class DeliveryStatus(StrEnum):
    """What the API did with one event of a batch."""

    STORED = "stored"
    """Stored for the first time."""
    DUPLICATE = "duplicate"
    """Already stored with identical content (a retry); nothing changed."""
    REJECTED = "rejected"
    """Invalid, or not sent by the authenticated device; never stored."""
    CONFLICT = "conflict"
    """Another event with the same id was stored before; never stored."""


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """Outcome of delivering one event.

    Attributes:
        event_id: The event concerned.
        status: What the API did with it.
        issues: Why it was rejected or conflicting (JSON Pointer paths into
            the batch).
    """

    event_id: UUID
    status: DeliveryStatus
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def delivered(self) -> bool:
        """Whether the event is stored at the API (now or before)."""
        return self.status in {DeliveryStatus.STORED, DeliveryStatus.DUPLICATE}


class DeliveryErrorKind(StrEnum):
    """Why a batch could not be delivered, and what that means for its events."""

    UNAVAILABLE = "unavailable"
    """Network failure, timeout, overload, or server error: retry later."""
    MISCONFIGURED = "misconfigured"
    """Wrong token, URL, or server: keep the events, an operator must act."""
    REJECTED = "rejected"
    """The API refused the batch as a whole: it can never be delivered."""


class DeliveryError(Exception):
    """A batch could not be delivered.

    Attributes:
        kind: Whether to retry, wait for an operator, or give up.
        status: HTTP status code, if the API answered.
        retry_after: Seconds the API asked the client to wait, if any.
    """

    def __init__(
        self,
        message: str,
        *,
        kind: DeliveryErrorKind,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retry_after = retry_after


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: they would carry the device token elsewhere."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Refuse every redirect; urllib then raises an ``HTTPError`` for it."""
        return


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _retry_after(value: str | None) -> float | None:
    if value is None or not value.strip().isdigit():
        return None
    return float(value.strip())


class HttpTransport:
    """Sends batches to ``POST /api/v1/events`` of a DebugLens API.

    Device tokens are only sent over HTTPS, except to loopback addresses
    (``localhost``, ``127.0.0.1``, ``::1``), unless ``allow_insecure_http`` is
    set explicitly. Redirects are never followed.

    Args:
        base_url: API base URL, for example ``https://gateway.example:8443``.
        token: The device token issued by ``debuglens-api devices add``.
        timeout: Seconds to wait for the API before giving up on a request.
        allow_insecure_http: Allow plain HTTP to non-loopback hosts, which
            exposes the token to anyone on the network path.
        user_agent: A product that names the sending application, such as
            ``my-gateway/1.2``; it goes in front of the SDK's own product
            (``debuglens-python/<version>``) in the ``User-Agent`` header.

    Raises:
        ValueError: For an unusable URL or token, or plain HTTP to a remote
            host without ``allow_insecure_http``.
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 10.0,
        allow_insecure_http: bool = False,
        user_agent: str | None = None,
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("base_url must be an absolute http(s) URL")
        if parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError("base_url must not contain credentials, a query, or a fragment")
        if parts.scheme == "http" and not allow_insecure_http and not _is_loopback(parts.hostname):
            raise ValueError(
                "refusing to send a device token over plain HTTP to a remote host; "
                "use https, or pass allow_insecure_http=True"
            )
        if not token or not token.isascii() or not token.isprintable() or " " in token:
            raise ValueError("token must be a non-empty printable ASCII string without spaces")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if user_agent is not None and not _PRODUCT.fullmatch(user_agent):
            raise ValueError(
                "user_agent must be a product such as 'my-gateway/1.2': letters, digits, "
                "and . _ + -, a slash, and a version"
            )
        self._user_agent = _USER_AGENT if user_agent is None else f"{user_agent} {_USER_AGENT}"
        self._url = base_url.rstrip("/") + INGEST_PATH
        self._token = token
        self._timeout = timeout
        self._opener = urllib.request.build_opener(_RefuseRedirects())

    @property
    def url(self) -> str:
        """The ingestion endpoint this transport posts to."""
        return self._url

    def __repr__(self) -> str:
        return f"HttpTransport(url={self._url!r})"  # never shows the token

    def send(self, events: Sequence[Event]) -> list[DeliveryResult]:
        """Post one batch and return a result per event, in order.

        Raises:
            DeliveryError: If the batch was not processed.
            ValueError: If the events do not fit into one batch.
        """
        request = urllib.request.Request(  # noqa: S310 - scheme validated in __init__
            self._url,
            data=encode_batch(events),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {self._token}",
                "User-Agent": self._user_agent,
            },
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                payload = response.read(_MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            _raise_for_status(error)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise DeliveryError(
                f"the API could not be reached at {self._url}",
                kind=DeliveryErrorKind.UNAVAILABLE,
            ) from error
        if len(payload) > _MAX_RESPONSE_BYTES:
            raise DeliveryError(
                "the API response is too large", kind=DeliveryErrorKind.MISCONFIGURED
            )
        return _parse_results(payload, events)


def _raise_for_status(error: urllib.error.HTTPError) -> NoReturn:
    status = error.code
    retry_after = _retry_after(error.headers.get("Retry-After") if error.headers else None)
    error.close()
    if status == _TOO_MANY_REQUESTS or status >= _SERVER_ERROR:
        kind = DeliveryErrorKind.UNAVAILABLE
        message = f"the API is temporarily unavailable (HTTP {status})"
    elif status in _CONFIGURATION_STATUSES or status in _REDIRECTION:
        kind = DeliveryErrorKind.MISCONFIGURED
        message = (
            f"the API refused the request (HTTP {status}); check the base URL and the device token"
        )
    else:
        kind = DeliveryErrorKind.REJECTED
        message = f"the API rejected the batch (HTTP {status})"
    raise DeliveryError(message, kind=kind, status=status, retry_after=retry_after) from None


def _unexpected(reason: str) -> DeliveryError:
    return DeliveryError(
        f"unexpected response from the API: {reason}", kind=DeliveryErrorKind.MISCONFIGURED
    )


def _parse_results(payload: bytes, events: Sequence[Event]) -> list[DeliveryResult]:
    try:
        document: object = json.loads(payload)
    except (ValueError, RecursionError):  # Python before 3.14 runs out of depth sooner
        raise _unexpected("not JSON") from None
    results = document.get("results") if isinstance(document, dict) else None
    if not isinstance(results, list) or len(results) != len(events):
        raise _unexpected("missing or incomplete 'results'")
    parsed: list[DeliveryResult] = []
    for event, item in zip(events, results, strict=True):
        if not isinstance(item, dict):
            raise _unexpected("malformed result")
        try:
            status = DeliveryStatus(str(item.get("status")))
        except ValueError:
            raise _unexpected("unknown delivery status") from None
        raw_issues = item.get("issues", [])
        issues = tuple(
            ValidationIssue(str(issue.get("path", "")), str(issue.get("message", "")))
            for issue in (raw_issues if isinstance(raw_issues, list) else [])
            if isinstance(issue, dict)
        )
        parsed.append(DeliveryResult(event_id=event.event_id, status=status, issues=issues))
    return parsed
