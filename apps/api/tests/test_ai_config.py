"""Settings of the optional AI analysis (ADR-015): off by default, explicit opt-in."""

import pytest
from pydantic import SecretStr, ValidationError

from debuglens_api.config import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_ANTHROPIC_URL,
    DEFAULT_OLLAMA_URL,
    Settings,
    format_validation_error,
    is_loopback_host,
    sends_plain_http_elsewhere,
)


def test_ai_analysis_is_off_by_default() -> None:
    settings = Settings()

    assert settings.ai_provider is None
    assert (settings.resolved_ai_url, settings.resolved_ai_model) == (None, None)
    assert settings.ai_timeout_seconds == 300


def test_ollama_needs_a_model_and_defaults_to_this_machine() -> None:
    settings = Settings(ai_provider="ollama", ai_model="llama3.2")

    assert (settings.resolved_ai_url, settings.resolved_ai_model) == (
        DEFAULT_OLLAMA_URL,
        "llama3.2",
    )
    with pytest.raises(ValidationError, match="AI_MODEL is required"):
        Settings(ai_provider="ollama")


def test_anthropic_needs_an_api_key_and_defaults_to_claude_opus() -> None:
    settings = Settings(ai_provider="anthropic", ai_anthropic_api_key=SecretStr("test-key"))

    assert (settings.resolved_ai_url, settings.resolved_ai_model) == (
        DEFAULT_ANTHROPIC_URL,
        DEFAULT_ANTHROPIC_MODEL,
    )
    assert DEFAULT_ANTHROPIC_MODEL == "claude-opus-5-5"
    with pytest.raises(ValidationError, match="AI_ANTHROPIC_API_KEY is required"):
        Settings(ai_provider="anthropic")


def test_the_provider_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEBUGLENS_API_AI_PROVIDER", " Ollama ")
    monkeypatch.setenv("DEBUGLENS_API_AI_MODEL", "qwen2.5:0.5b")
    monkeypatch.setenv("DEBUGLENS_API_AI_OLLAMA_URL", "http://127.0.0.1:11434/")

    settings = Settings()

    assert settings.ai_provider == "ollama"
    assert settings.resolved_ai_url == "http://127.0.0.1:11434"
    assert settings.resolved_ai_model == "qwen2.5:0.5b"


def test_blank_values_configure_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PROVIDER", "MODEL", "OLLAMA_URL", "ANTHROPIC_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(f"DEBUGLENS_API_AI_{name}", "")

    assert Settings().ai_provider is None


@pytest.mark.parametrize(
    "values",
    [
        {"ai_model": "llama3.2"},
        {"ai_allow_insecure": True},
        {"ai_ollama_url": "http://127.0.0.1:11434"},
        {"ai_anthropic_api_key": "test-key"},
        {"ai_provider": "ollama", "ai_model": "x", "ai_anthropic_api_key": "test-key"},
        {"ai_provider": "anthropic", "ai_anthropic_api_key": "k", "ai_ollama_url": "http://[::1]"},
    ],
)
def test_settings_of_another_provider_are_refused(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="only appl"):
        Settings.model_validate(values)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://127.0.0.1:11434",
        "http://",
        "http://user:secret@127.0.0.1:11434",
        "http://127.0.0.1:11434?model=x",
        "http://127.0.0.1:11434#x",
        "http://127.0.0.1:99999",
        "not a url",
    ],
)
def test_invalid_provider_urls_are_refused(url: str) -> None:
    with pytest.raises(ValidationError) as caught:
        Settings(ai_provider="ollama", ai_model="llama3.2", ai_ollama_url=url)

    assert "secret" not in format_validation_error(caught.value)


@pytest.mark.parametrize("model", ["llama 3", "x" * 201, "bad\tname"])
def test_invalid_model_names_are_refused(model: str) -> None:
    with pytest.raises(ValidationError, match="model name"):
        Settings(ai_provider="ollama", ai_model=model)


def test_plain_http_to_another_machine_needs_an_explicit_opt_in() -> None:
    remote = {"ai_provider": "ollama", "ai_model": "llama3.2", "ai_ollama_url": "http://gpu.lan"}

    with pytest.raises(ValidationError, match="plain HTTP to another machine"):
        Settings.model_validate(remote)
    assert Settings.model_validate({**remote, "ai_allow_insecure": True}).resolved_ai_url == (
        "http://gpu.lan"
    )
    secure = {**remote, "ai_ollama_url": "https://gpu.lan:8443/ollama"}
    assert Settings.model_validate(secure).resolved_ai_url == "https://gpu.lan:8443/ollama"


def test_the_api_key_is_never_shown() -> None:
    settings = Settings(
        ai_provider="anthropic", ai_anthropic_api_key=SecretStr("sk-ant-test-secret")
    )

    assert "sk-ant-test-secret" not in repr(settings)
    assert "sk-ant-test-secret" not in str(settings.model_dump())


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        ("localhost", True),
        ("LOCALHOST", True),
        ("127.0.0.1", True),
        ("127.8.9.10", True),
        ("::1", True),
        ("192.168.1.20", False),
        ("ollama.lan", False),
    ],
)
def test_loopback_hosts_are_recognized(host: str, loopback: bool) -> None:
    assert is_loopback_host(host) is loopback


def test_plain_http_is_only_accepted_on_this_machine() -> None:
    assert not sends_plain_http_elsewhere("http://127.0.0.1:11434")
    assert not sends_plain_http_elsewhere("http://[::1]:11434")
    assert not sends_plain_http_elsewhere("https://ollama.lan")
    assert sends_plain_http_elsewhere("http://ollama.lan")
