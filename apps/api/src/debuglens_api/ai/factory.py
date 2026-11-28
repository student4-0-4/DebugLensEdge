"""Opening the AI provider that the settings select (ADR-015)."""

from debuglens_api.ai.ollama import OllamaProvider
from debuglens_api.ai.provider import AnalysisProvider
from debuglens_api.config import Settings


class ProviderConfigurationError(Exception):
    """The selected AI provider cannot be used as configured."""


def open_provider(settings: Settings) -> AnalysisProvider | None:
    """The provider that ``settings`` select, or None while AI analysis is off.

    Raises:
        ProviderConfigurationError: If ``anthropic`` is selected but the
            ``anthropic`` extra is not installed.
    """
    url = settings.resolved_ai_url
    model = settings.resolved_ai_model
    if settings.ai_provider is None or url is None or model is None:
        return None
    if settings.ai_provider == "ollama":
        return OllamaProvider(url, model)
    key = settings.ai_anthropic_api_key
    if key is None:  # pragma: no cover - the settings require the key
        raise ProviderConfigurationError("DEBUGLENS_API_AI_ANTHROPIC_API_KEY is not set")
    try:
        # Imported only when selected: the Anthropic SDK is an optional dependency.
        from debuglens_api.ai.anthropic_provider import AnthropicProvider  # noqa: PLC0415
    except ImportError as error:
        raise ProviderConfigurationError(
            "The anthropic AI provider is not installed: install debuglens-api[anthropic], or "
            f"unset DEBUGLENS_API_AI_PROVIDER to keep AI analysis off ({error})"
        ) from error
    return AnthropicProvider(url, model, key.get_secret_value())
