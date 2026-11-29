"""The local AI provider: a model on an Ollama server that the operator runs (ADR-015).

Requests go to Ollama's chat API (``POST /api/chat``) with ``stream: false``,
the answer's JSON Schema as ``format`` (structured output), ``temperature: 0``,
and a context window sized to the request. Only the standard library is used.
Proxy settings from the environment are ignored and redirects are refused, so
the brief goes only to the configured server.
"""

import json
import ssl
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Final

from debuglens_api.ai.provider import (
    Location,
    ProviderError,
    ProviderReply,
    canonical_json,
    safe_text,
)

CHAT_PATH: Final = "/api/chat"

MIN_CONTEXT_TOKENS: Final = 8_192
MAX_CONTEXT_TOKENS: Final = 32_768
ANSWER_TOKENS: Final = 4_096
"""Tokens of the context window kept free for the answer."""

_CHARS_PER_TOKEN: Final = 3  # conservative for JSON-heavy text
_MAX_REPLY_BYTES: Final = 1024 * 1024
_MAX_ERROR_BYTES: Final = 4096
_BODY_KEYS: Final = frozenset({"model", "messages", "stream", "format", "options"})
_NOT_FOUND: Final = 404


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Answer redirects with their own status instead of following them."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Follow no redirect: the brief goes only to the configured server."""
        return


def context_tokens(characters: int) -> int:
    """The context window for a request of ``characters`` characters, in tokens.

    Ollama's default window (4,096 tokens) cuts long requests silently, so each
    request sets ``num_ctx``: an estimate of the request's tokens plus room for
    the answer, rounded up to a multiple of 1,024, within
    :data:`MIN_CONTEXT_TOKENS` and :data:`MAX_CONTEXT_TOKENS`.
    """
    needed = -(-characters // _CHARS_PER_TOKEN) + ANSWER_TOKENS
    rounded = -(-needed // 1024) * 1024
    return max(MIN_CONTEXT_TOKENS, min(MAX_CONTEXT_TOKENS, rounded))


class OllamaProvider:
    """A model on an Ollama server, asked through Ollama's chat API."""

    name: Final = "ollama"
    location: Final = Location.LOCAL

    def __init__(self, base_url: str, model: str) -> None:
        """Ask ``model`` on the Ollama server at ``base_url``."""
        self._base_url = base_url.rstrip("/")
        self._model = model
        handlers: list[urllib.request.BaseHandler] = [
            urllib.request.ProxyHandler({}),
            _RefuseRedirects(),
        ]
        if self._base_url.startswith("https:"):
            handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        self._opener = urllib.request.build_opener(*handlers)

    @property
    def model(self) -> str:
        """The model that is asked."""
        return self._model

    @property
    def url(self) -> str:
        """Ollama's chat API on the configured server."""
        return self._base_url + CHAT_PATH

    def headers(self) -> dict[str, str]:
        """The headers of each request."""
        return {"Content-Type": "application/json", "Accept": "application/json"}

    def build_body(
        self, instructions: str, brief: str, schema: Mapping[str, object]
    ) -> dict[str, object]:
        """A chat request with the instructions as system message and the brief as user message."""
        characters = len(instructions) + len(brief) + len(json.dumps(schema))
        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": brief},
            ],
            "stream": False,
            "format": dict(schema),
            "options": {"temperature": 0, "num_ctx": context_tokens(characters)},
        }

    def send(self, body: Mapping[str, object], timeout: float) -> ProviderReply:
        """Send the request body exactly as it was built, and read the answer."""
        if set(body) - _BODY_KEYS:
            raise ProviderError("The stored request is not one that DebugLens sends to Ollama.")
        request = urllib.request.Request(  # noqa: S310 (the URL is validated configuration)
            self.url, data=canonical_json(body), headers=self.headers(), method="POST"
        )
        try:
            with self._opener.open(request, timeout=timeout) as response:
                raw: bytes = response.read(_MAX_REPLY_BYTES + 1)
        except urllib.error.HTTPError as error:
            raise ProviderError(self._http_error(error)) from None
        except urllib.error.URLError as error:
            if isinstance(error.reason, ssl.SSLError):
                raise ProviderError(
                    f"The TLS connection to Ollama at {self._base_url} failed: the server's "
                    "certificate could not be verified."
                ) from None
            if isinstance(error.reason, TimeoutError):
                raise ProviderError(_timeout(timeout)) from None
            raise ProviderError(f"Ollama could not be reached at {self._base_url}.") from None
        except TimeoutError:
            raise ProviderError(_timeout(timeout)) from None
        except OSError:
            raise ProviderError(f"The connection to Ollama at {self._base_url} failed.") from None
        if len(raw) > _MAX_REPLY_BYTES:
            raise ProviderError("Ollama's reply is too large to be read.")
        return _reply(raw)

    def close(self) -> None:
        """Nothing to release: each request uses its own connection."""

    def _http_error(self, error: urllib.error.HTTPError) -> str:
        detail = ""
        try:
            data: object = json.loads(error.read(_MAX_ERROR_BYTES))
        except (OSError, ValueError, RecursionError):
            data = None
        finally:
            error.close()
        if isinstance(data, dict) and isinstance(data.get("error"), str):
            detail = ": " + safe_text(data["error"], 200)
        if error.code == _NOT_FOUND:
            return (
                f"Ollama answered 404 Not Found{detail}. Pull the model with "
                f"'ollama pull {self._model}', or check that {self._base_url} is an Ollama server."
            )
        return f"Ollama answered HTTP {error.code}{detail}."


def _timeout(timeout: float) -> str:
    return f"Ollama did not answer within {timeout:g} seconds."


def _reply(raw: bytes) -> ProviderReply:
    try:
        data: object = json.loads(raw)
    except (ValueError, RecursionError):  # Python before 3.14 runs out of depth sooner
        raise ProviderError("Ollama's reply is not JSON.") from None
    if not isinstance(data, dict):
        raise ProviderError("Ollama's reply is not a JSON object.")
    if isinstance(data.get("error"), str):
        raise ProviderError(f"Ollama reported an error: {safe_text(data['error'], 200)}.")
    message = data.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or data.get("done") is not True:
        raise ProviderError("Ollama's reply has no complete answer.")
    if data.get("done_reason") not in (None, "stop"):
        raise ProviderError(
            "The model's answer was cut off before it ended (a length or context limit)."
        )
    model = data.get("model")
    return ProviderReply(text=content, model=model if isinstance(model, str) else None)
