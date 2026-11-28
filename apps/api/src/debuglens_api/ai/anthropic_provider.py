"""The remote AI provider: Claude through Anthropic's official SDK (ADR-015).

Installed with ``debuglens-api[anthropic]``; this is the only module that
imports the SDK. Requests use the Messages API with structured output
(``output_config.format``), adaptive thinking at effort ``high``, and
Anthropic's server-side fallback for requests the model declines
(``fallbacks: "default"``). The client gets the configured API key explicitly,
so credentials in the environment or in profile files are never used; it sends
no OpenTelemetry spans, ignores proxy settings from the environment, refuses
redirects, and verifies TLS with the operating system's trust store.
"""

import ssl
from collections.abc import Mapping
from typing import Any, Final, cast

import anthropic
import httpx2

from debuglens_api.ai.provider import Location, ProviderError, ProviderReply
from debuglens_api.logging_config import quiet_http_clients

MESSAGES_PATH: Final = "/v1/messages"

BETAS: Final = ("server-side-fallback-2026-07-01",)
"""Beta features the requests use: Anthropic's server-side refusal fallback."""

MAX_TOKENS: Final = 16_000
"""Tokens the model may write at most, thinking included."""

EFFORT: Final = "high"

_BODY_KEYS: Final = frozenset(
    {"model", "max_tokens", "system", "messages", "thinking", "output_config", "fallbacks"}
)
_CUT_OFF: Final = frozenset({"max_tokens", "model_context_window_exceeded"})


class AnthropicProvider:
    """Claude, asked through Anthropic's Messages API."""

    name: Final = "anthropic"
    location: Final = Location.REMOTE

    def __init__(self, base_url: str, model: str, api_key: str, *, max_retries: int = 1) -> None:
        """Ask ``model`` at ``base_url`` (Anthropic's API or a gateway) with ``api_key``."""
        self._base_url = base_url.rstrip("/")
        self._model = model
        transport = httpx2.HTTPTransport(verify=ssl.create_default_context(), retries=0)
        http_client = anthropic.DefaultHttpxClient(
            transport=transport, trust_env=False, follow_redirects=False
        )
        self._client = anthropic.Anthropic(
            api_key=api_key,
            base_url=self._base_url,
            max_retries=max_retries,
            open_telemetry=False,
            http_client=http_client,
        )
        quiet_http_clients()  # importing the SDK may have raised its log levels

    @property
    def model(self) -> str:
        """The model that is asked."""
        return self._model

    def close(self) -> None:
        """Close the client's connections."""
        self._client.close()

    @property
    def url(self) -> str:
        """The Messages API at the configured base URL."""
        return self._base_url + MESSAGES_PATH

    def headers(self) -> dict[str, str]:
        """The headers DebugLens chooses; the SDK adds the API key and its version headers."""
        return {"anthropic-beta": ",".join(BETAS)}

    def build_body(
        self, instructions: str, brief: str, schema: Mapping[str, object]
    ) -> dict[str, object]:
        """A Messages API request: the instructions as system prompt, the brief as message."""
        return {
            "model": self._model,
            "max_tokens": MAX_TOKENS,
            "system": instructions,
            "messages": [{"role": "user", "content": brief}],
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": EFFORT,
                "format": {"type": "json_schema", "schema": dict(schema)},
            },
            "fallbacks": "default",
        }

    def send(self, body: Mapping[str, object], timeout: float) -> ProviderReply:
        """Send the request body as it was built, and read the model's answer."""
        if set(body) - _BODY_KEYS:
            raise ProviderError("The stored request is not one that DebugLens sends to Anthropic.")
        parameters = cast("dict[str, Any]", dict(body))
        try:
            message = self._client.with_options(timeout=timeout).beta.messages.create(
                **parameters, betas=list(BETAS)
            )
        except anthropic.AuthenticationError:
            raise ProviderError("Anthropic rejected the API key.") from None
        except anthropic.PermissionDeniedError:
            raise ProviderError(
                "Anthropic refused the request: the API key may not use this model or feature."
            ) from None
        except anthropic.NotFoundError:
            raise ProviderError(f"Anthropic does not offer the model '{self._model}'.") from None
        except anthropic.RateLimitError:
            raise ProviderError(
                "Anthropic's rate limit was reached; request the analysis again later."
            ) from None
        except anthropic.APIStatusError as error:
            raise ProviderError(f"Anthropic answered HTTP {error.status_code}.") from None
        except anthropic.APITimeoutError:
            raise ProviderError(f"Anthropic did not answer within {timeout:g} seconds.") from None
        except anthropic.APIConnectionError:
            raise ProviderError(f"Anthropic could not be reached at {self._base_url}.") from None
        if message.stop_reason == "refusal":
            details = message.stop_details
            category = None if details is None else details.category
            raise ProviderError(
                "The model declined to analyze this incident"
                + ("" if category is None else f" (category: {category})")
                + "."
            )
        if message.stop_reason in _CUT_OFF:
            raise ProviderError("The model's answer was cut off before it ended.")
        text = "".join(block.text for block in message.content if block.type == "text")
        if not text:
            raise ProviderError("The model gave no answer.")
        return ProviderReply(text=text, model=message.model)
