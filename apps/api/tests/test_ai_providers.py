"""The AI providers against local stand-ins for Ollama and Anthropic's API (ADR-015)."""

import json
import logging
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from ai_testing import (
    FakeProviderServer,
    Reply,
    anthropic_reply,
    closed_port,
    ollama_reply,
)
from pydantic import SecretStr

from debuglens_api.ai.anthropic_provider import BETAS, AnthropicProvider
from debuglens_api.ai.factory import ProviderConfigurationError, open_provider
from debuglens_api.ai.ollama import OllamaProvider, context_tokens
from debuglens_api.ai.provider import AnalysisProvider, Location, ProviderError, canonical_json
from debuglens_api.config import Settings

SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"summary": {"type": "array", "items": {"type": "string"}}},
    "required": ["summary"],
    "additionalProperties": False,
}
INSTRUCTIONS = "Answer with JSON."
BRIEF = '{"findings":[{"label":"F1"}]}'
KEY = "sk-ant-test-0123456789"
_OPENED: list[AnalysisProvider] = []


@pytest.fixture(autouse=True)
def close_providers() -> Iterator[None]:
    """Close every provider a test opened, so that no connection is left open."""
    yield
    while _OPENED:
        _OPENED.pop().close()


def opened(provider: AnalysisProvider | None) -> AnalysisProvider | None:
    if provider is not None:
        _OPENED.append(provider)
    return provider


@pytest.fixture
def server() -> Iterator[FakeProviderServer]:
    with FakeProviderServer() as running:
        yield running


@pytest.fixture
def other_server() -> Iterator[FakeProviderServer]:
    """A second server: where requests must never go."""
    with FakeProviderServer() as running:
        yield running


# -- Ollama --------------------------------------------------------------------------


def ollama(server: FakeProviderServer) -> OllamaProvider:
    return OllamaProvider(server.url, "llama3.2")


def test_ollama_receives_exactly_the_body_that_was_built(server: FakeProviderServer) -> None:
    provider = ollama(server)
    body = provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA)
    server.reply(ollama_reply('{"summary": []}'))

    reply = provider.send(body, timeout=5)

    [request] = server.requests
    assert (request.method, request.path) == ("POST", "/api/chat")
    assert request.headers["content-type"] == "application/json"
    assert request.body == canonical_json(body)
    assert body == {
        "model": "llama3.2",
        "messages": [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": BRIEF},
        ],
        "stream": False,
        "format": SCHEMA,
        "options": {"temperature": 0, "num_ctx": 8192},
    }
    assert (reply.text, reply.model) == ('{"summary": []}', "llama3.2:latest")
    assert (provider.name, provider.location, provider.url) == (
        "ollama",
        Location.LOCAL,
        f"{server.url}/api/chat",
    )


@pytest.mark.parametrize(
    ("characters", "tokens"),
    [(0, 8192), (30_000, 14_336), (60_000, 24_576), (1_000_000, 32_768)],
)
def test_the_context_window_fits_the_request(characters: int, tokens: int) -> None:
    assert context_tokens(characters) == tokens


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (Reply(status=404, body={"error": "model 'llama3.2' not found"}), "ollama pull llama3.2"),
        (Reply(status=500, body={"error": "out of memory"}), "HTTP 500: out of memory"),
        (Reply(body=b"<html>"), "not JSON"),
        (Reply(body=[1, 2]), "not a JSON object"),
        (Reply(body={"error": "the model failed"}), "reported an error: the model failed"),
        (Reply(body={"message": {"content": "{}"}, "done": False}), "no complete answer"),
        (ollama_reply("{}", done_reason="length"), "cut off"),
    ],
)
def test_ollama_failures_are_explained(
    server: FakeProviderServer, reply: Reply, message: str
) -> None:
    provider = ollama(server)
    server.reply(reply)

    with pytest.raises(ProviderError, match=message):
        provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)


def test_an_unreachable_ollama_is_reported() -> None:
    provider = OllamaProvider(f"http://127.0.0.1:{closed_port()}", "llama3.2")

    with pytest.raises(ProviderError, match="could not be reached"):
        provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)


def test_a_slow_ollama_times_out(server: FakeProviderServer) -> None:
    provider = ollama(server)
    server.reply(Reply(body={}, delay=1.0))

    with pytest.raises(ProviderError, match=r"did not answer within 0\.2 seconds"):
        provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=0.2)


def test_ollama_redirects_are_not_followed(
    server: FakeProviderServer, other_server: FakeProviderServer
) -> None:
    provider = ollama(server)
    server.reply(Reply(status=307, headers={"Location": f"{other_server.url}/api/chat"}))

    with pytest.raises(ProviderError, match="HTTP 307"):
        provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)

    assert other_server.requests == []


def test_ollama_requests_ignore_proxies_from_the_environment(
    server: FakeProviderServer, other_server: FakeProviderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, other_server.url)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    provider = ollama(server)
    server.reply(ollama_reply('{"summary": []}'))

    provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)

    assert (len(server.requests), other_server.requests) == (1, [])


def test_ollama_refuses_to_send_a_body_it_does_not_build(server: FakeProviderServer) -> None:
    with pytest.raises(ProviderError, match="not one that DebugLens sends"):
        ollama(server).send({"model": "llama3.2", "keep_alive": -1}, timeout=5)

    assert server.requests == []


# -- Anthropic -----------------------------------------------------------------------


def claude(server: FakeProviderServer) -> AnthropicProvider:
    provider = AnthropicProvider(server.url, "claude-opus-5-5", KEY, max_retries=0)
    _OPENED.append(provider)
    return provider


def test_anthropic_receives_the_body_that_was_built(server: FakeProviderServer) -> None:
    provider = claude(server)
    body = provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA)
    server.reply(anthropic_reply('{"summary": []}', model="claude-opus-5-5"))

    reply = provider.send(body, timeout=5)

    [request] = server.requests
    assert request.method == "POST"
    assert request.path.startswith("/v1/messages")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert set(BETAS) <= set(request.headers["anthropic-beta"].split(","))
    assert "anthropic-version" in request.headers
    assert "traceparent" not in request.headers
    assert request.json() == body
    assert body == {
        "model": "claude-opus-5-5",
        "max_tokens": 16_000,
        "system": INSTRUCTIONS,
        "messages": [{"role": "user", "content": BRIEF}],
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
        "fallbacks": "default",
    }
    assert (reply.text, reply.model) == ('{"summary": []}', "claude-opus-5-5")
    assert (provider.name, provider.location, provider.url) == (
        "anthropic",
        Location.REMOTE,
        f"{server.url}/v1/messages",
    )


def test_the_model_that_answered_is_reported(server: FakeProviderServer) -> None:
    provider = claude(server)
    server.reply(anthropic_reply('{"summary": []}', model="claude-opus-4-8"))

    reply = provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)

    assert reply.model == "claude-opus-4-8"


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (
            anthropic_reply(
                "", stop_reason="refusal", stop_details={"type": "refusal", "category": "cyber"}
            ),
            r"declined to analyze this incident \(category: cyber\)",
        ),
        (anthropic_reply("{", stop_reason="max_tokens"), "cut off"),
        (anthropic_reply(""), "gave no answer"),
        (
            Reply(status=401, body={"type": "error", "error": {"type": "authentication_error"}}),
            "rejected the API key",
        ),
        (
            Reply(status=404, body={"type": "error", "error": {"type": "not_found_error"}}),
            "does not offer the model 'claude-opus-5-5'",
        ),
        (
            Reply(status=429, body={"type": "error", "error": {"type": "rate_limit_error"}}),
            "rate limit",
        ),
        (Reply(status=500, body={"type": "error", "error": {"type": "api_error"}}), "HTTP 500"),
    ],
)
def test_anthropic_failures_are_explained(
    server: FakeProviderServer, reply: Reply, message: str
) -> None:
    provider = claude(server)
    server.reply(reply)

    with pytest.raises(ProviderError, match=message) as caught:
        provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)

    assert KEY not in str(caught.value)


def test_an_unreachable_anthropic_is_reported() -> None:
    provider = AnthropicProvider(
        f"http://127.0.0.1:{closed_port()}", "claude-opus-5-5", KEY, max_retries=0
    )
    _OPENED.append(provider)

    with pytest.raises(ProviderError, match="could not be reached"):
        provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)


def test_anthropic_requests_use_only_the_configured_key_url_and_route(
    server: FakeProviderServer, other_server: FakeProviderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-the-environment")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "token-from-the-environment")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", other_server.url)
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, other_server.url)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    provider = claude(server)
    server.reply(anthropic_reply('{"summary": []}'))

    provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)

    [request] = server.requests
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert "x-api-key" not in request.headers
    assert other_server.requests == []


def test_anthropic_redirects_are_not_followed(
    server: FakeProviderServer, other_server: FakeProviderServer
) -> None:
    provider = claude(server)
    server.reply(Reply(status=307, headers={"Location": f"{other_server.url}/v1/messages"}))

    with pytest.raises(ProviderError, match="HTTP 307"):
        provider.send(provider.build_body(INSTRUCTIONS, BRIEF, SCHEMA), timeout=5)

    assert other_server.requests == []


def test_anthropic_refuses_to_send_a_body_it_does_not_build(server: FakeProviderServer) -> None:
    with pytest.raises(ProviderError, match="not one that DebugLens sends"):
        claude(server).send({"model": "claude-opus-5-5", "temperature": 0}, timeout=5)

    assert server.requests == []


def test_the_sdk_never_logs_below_warnings(server: FakeProviderServer) -> None:
    root = logging.getLogger()
    level = root.level
    root.setLevel(logging.DEBUG)
    try:
        claude(server)

        for name in ("anthropic", "httpx2", "httpcore2"):
            assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING
    finally:
        root.setLevel(level)


# -- choosing the provider -----------------------------------------------------------


def test_no_provider_is_opened_while_ai_analysis_is_off() -> None:
    assert open_provider(Settings()) is None


def test_the_configured_provider_is_opened() -> None:
    ollama_provider = opened(open_provider(Settings(ai_provider="ollama", ai_model="qwen2.5:0.5b")))
    claude_provider = opened(
        open_provider(
            Settings(
                ai_provider="anthropic",
                ai_anthropic_api_key=SecretStr(KEY),
                ai_model="claude-sonnet-5-5",
            )
        )
    )

    assert isinstance(ollama_provider, OllamaProvider)
    assert (ollama_provider.model, ollama_provider.url) == (
        "qwen2.5:0.5b",
        "http://127.0.0.1:11434/api/chat",
    )
    assert isinstance(claude_provider, AnthropicProvider)
    assert (claude_provider.model, claude_provider.url) == (
        "claude-sonnet-5-5",
        "https://api.anthropic.com/v1/messages",
    )


def test_the_remote_provider_needs_the_optional_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # As if the Anthropic SDK were not installed: the adapter cannot be imported.
    monkeypatch.setitem(sys.modules, "debuglens_api.ai.anthropic_provider", None)

    with pytest.raises(ProviderConfigurationError, match=r"install debuglens-api\[anthropic\]"):
        open_provider(Settings(ai_provider="anthropic", ai_anthropic_api_key=SecretStr(KEY)))


_PROBE = """
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from debuglens_api.ai.factory import open_provider
from debuglens_api.app import create_app
from debuglens_api.cli import main
from debuglens_api.config import Settings

with TestClient(create_app(Settings())):
    pass
open_provider(Settings(ai_provider="ollama", ai_model="llama3.2")).close()
Path("modules.json").write_text(json.dumps(sorted(sys.modules)), encoding="utf-8")
"""


def test_the_anthropic_sdk_is_imported_only_when_selected(tmp_path: Path) -> None:
    # A fresh interpreter: this test process has imported the SDK already.
    completed = subprocess.run(
        [sys.executable, "-I", "-c", _PROBE],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert completed.returncode == 0, completed.stderr
    modules = json.loads((tmp_path / "modules.json").read_text(encoding="utf-8"))
    loaded = {name.partition(".")[0] for name in modules}
    assert loaded.isdisjoint({"anthropic"})
    assert "debuglens_api" in loaded
