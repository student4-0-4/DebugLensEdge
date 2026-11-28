"""The AI provider port (ADR-015): how DebugLens asks a model to analyze an incident.

An adapter builds the body of a request from the instructions, the brief, and
the JSON Schema of the expected answer, and sends such a body. The body is
built when an operator reviews it and sent later, exactly as it was approved
and stored.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol


class Location(StrEnum):
    """Where a provider's model runs, which decides who receives the brief."""

    LOCAL = "local"
    """A model server that the operator runs."""
    REMOTE = "remote"
    """A service of a third party: the brief leaves the installation."""


PROVIDER_LOCATIONS: Final[Mapping[str, Location]] = {
    "ollama": Location.LOCAL,
    "anthropic": Location.REMOTE,
}
"""Where each provider's model runs, by provider name."""


@dataclass(frozen=True, slots=True)
class ProviderReply:
    """A provider's answer: the model's text, and the model that wrote it."""

    text: str
    model: str | None


class ProviderError(Exception):
    """The provider gave no usable answer.

    The message says why in words that are safe to store and show to
    operators: it never contains the request, the answer, or credentials.
    """


class AnalysisProvider(Protocol):
    """A model that analyzes incidents: an adapter of the AI port."""

    @property
    def name(self) -> str:
        """The provider's name in configuration: ``ollama`` or ``anthropic``."""
        ...

    @property
    def location(self) -> Location:
        """Where the provider's model runs."""
        ...

    @property
    def model(self) -> str:
        """The model that is asked."""
        ...

    @property
    def url(self) -> str:
        """Where requests are sent."""
        ...

    def headers(self) -> dict[str, str]:
        """The headers DebugLens sets on its requests, other than credentials."""
        ...

    def build_body(
        self, instructions: str, brief: str, schema: Mapping[str, object]
    ) -> dict[str, object]:
        """The request body that asks the model to answer ``brief`` in the shape of ``schema``."""
        ...

    def send(self, body: Mapping[str, object], timeout: float) -> ProviderReply:
        """Send a body that :meth:`build_body` built, and wait for the answer.

        Raises:
            ProviderError: If the provider gives no usable answer in time.
        """
        ...

    def close(self) -> None:
        """Release the provider's connections."""
        ...


def canonical_json(value: object) -> bytes:
    """``value`` as DebugLens sends, stores, and digests JSON: compact UTF-8, keys in order."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def safe_text(text: str, limit: int) -> str:
    """``text`` with control characters replaced by spaces, cut to ``limit`` characters."""
    cleaned = "".join(char if char.isprintable() else " " for char in text).strip()
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"
