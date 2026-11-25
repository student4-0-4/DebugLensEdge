"""RFC 9457 problem details for every error response.

All errors, including unknown routes, unsupported methods, invalid requests,
and unexpected failures, are answered with ``application/problem+json``.
Problem bodies never echo request input and never contain stack traces.
"""

from collections.abc import Mapping
from http import HTTPStatus
from typing import Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_MEDIA_TYPE: Final = "application/problem+json"

# HTTPStatus names for 422 differ between Python 3.11 and 3.13+.
_UNPROCESSABLE: Final = 422


class Problem(BaseModel):
    """Problem details (RFC 9457) describing why a request failed."""

    type: str = Field(
        default="about:blank",
        description=(
            "URI identifying the problem type; 'about:blank' means the HTTP status says it all."
        ),
    )
    title: str = Field(description="Short summary of the problem type (the HTTP status phrase).")
    status: int = Field(description="HTTP status code.")
    detail: str | None = Field(default=None, description="Explanation specific to this request.")


def problem_response(
    status: int,
    detail: str | None = None,
    *,
    headers: Mapping[str, str] | None = None,
    extensions: Mapping[str, object] | None = None,
) -> JSONResponse:
    """Build an ``application/problem+json`` response."""
    content: dict[str, object] = {
        "type": "about:blank",
        "title": HTTPStatus(status).phrase,
        "status": status,
    }
    if detail:
        content["detail"] = detail
    if extensions:
        content.update(extensions)
    return JSONResponse(
        content,
        status_code=status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=dict(headers) if headers else None,
    )


async def _http_error(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, StarletteHTTPException):  # pragma: no cover - routing guarantees it
        return problem_response(HTTPStatus.INTERNAL_SERVER_ERROR)
    detail: str | None = error.detail
    if detail == HTTPStatus(error.status_code).phrase:
        detail = None  # adds nothing to the title
    return problem_response(error.status_code, detail, headers=error.headers)


async def _invalid_request(_request: Request, error: Exception) -> JSONResponse:
    errors: list[dict[str, str]] = []
    if isinstance(error, RequestValidationError):
        errors = [
            {
                "path": "/" + "/".join(str(part) for part in issue["loc"]),
                "message": str(issue["msg"]),
            }
            for issue in error.errors()
        ]
    return problem_response(
        _UNPROCESSABLE,
        "The request does not match the API contract.",
        extensions={"errors": errors},
    )


async def _unexpected_error(_request: Request, _error: Exception) -> JSONResponse:
    # The server still logs the exception; the client learns nothing internal.
    return problem_response(HTTPStatus.INTERNAL_SERVER_ERROR)


def install_problem_handlers(app: FastAPI) -> None:
    """Answer every error raised while handling a request with problem details."""
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(Exception, _unexpected_error)
