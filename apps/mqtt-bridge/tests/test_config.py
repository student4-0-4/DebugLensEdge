"""Bridge settings: defaults, environment variables, and validation."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from debuglens_mqtt_bridge.config import (
    ENV_PREFIX,
    BridgeSettings,
    format_validation_error,
    get_settings,
    is_loopback_host,
)

TOKENS = Path("mqtt-bridge-tokens.toml")


def settings(**values: object) -> BridgeSettings:
    return BridgeSettings.model_validate({"tokens_file": TOKENS, **values})


def test_defaults_connect_to_local_services_without_tls() -> None:
    defaults = settings()

    assert defaults.api_url == "http://127.0.0.1:8000"
    assert defaults.mqtt_host == "127.0.0.1"
    assert defaults.resolved_mqtt_tls is False
    assert defaults.resolved_mqtt_port == 1883
    assert defaults.mqtt_client_id == "debuglens-mqtt-bridge"
    assert defaults.topic_filter == "debuglens/v1/#"


def test_remote_brokers_use_tls_by_default() -> None:
    remote = settings(mqtt_host="broker.example")

    assert remote.resolved_mqtt_tls is True
    assert remote.resolved_mqtt_port == 8883


def test_tls_can_be_turned_off_explicitly() -> None:
    plain = settings(mqtt_host="broker.example", mqtt_tls=False)

    assert plain.resolved_mqtt_tls is False
    assert plain.resolved_mqtt_port == 1883


def test_a_ca_file_turns_tls_on_even_for_local_brokers() -> None:
    assert settings(mqtt_ca_file=Path("ca.pem")).resolved_mqtt_tls is True


def test_a_ca_file_contradicts_disabled_tls() -> None:
    with pytest.raises(ValidationError, match="MQTT_CA_FILE"):
        settings(mqtt_ca_file=Path("ca.pem"), mqtt_tls=False)


def test_an_explicit_port_wins() -> None:
    assert settings(mqtt_port=11883).resolved_mqtt_port == 11883


def test_the_token_file_is_required() -> None:
    with pytest.raises(ValidationError) as excinfo:
        BridgeSettings()

    assert f"{ENV_PREFIX}TOKENS_FILE" in format_validation_error(excinfo.value)


def test_settings_come_from_prefixed_environment_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(f"{ENV_PREFIX}TOKENS_FILE", "tokens.toml")
    monkeypatch.setenv(f"{ENV_PREFIX}MQTT_HOST", "broker.example")
    monkeypatch.setenv(f"{ENV_PREFIX}MQTT_USERNAME", "bridge")
    monkeypatch.setenv(f"{ENV_PREFIX}MQTT_PASSWORD", "very-secret")
    monkeypatch.setenv(f"{ENV_PREFIX}LOG_LEVEL", " debug ")

    loaded = get_settings()

    assert loaded.tokens_file == Path("tokens.toml")
    assert loaded.mqtt_host == "broker.example"
    assert loaded.mqtt_username == "bridge"
    assert loaded.mqtt_password is not None
    assert loaded.mqtt_password.get_secret_value() == "very-secret"
    assert loaded.log_level == "DEBUG"
    assert "very-secret" not in repr(loaded)
    assert "very-secret" not in str(loaded)


def test_a_password_needs_a_username() -> None:
    with pytest.raises(ValidationError, match="MQTT_USERNAME"):
        settings(mqtt_password="secret")


@pytest.mark.parametrize("prefix", ["", "/debuglens", "debuglens/", "debuglens/#", "a/+/b"])
def test_topic_prefixes_must_be_plain_topics(prefix: str) -> None:
    with pytest.raises(ValidationError, match="mqtt_topic_prefix"):
        settings(mqtt_topic_prefix=prefix)


def test_a_custom_topic_prefix_changes_the_subscription() -> None:
    assert settings(mqtt_topic_prefix="plant-7/debuglens").topic_filter == "plant-7/debuglens/#"


@pytest.mark.parametrize(
    "url", ["ftp://127.0.0.1", "127.0.0.1:8000", "http://user:pw@127.0.0.1", "http://h/?a=1"]
)
def test_the_api_url_must_be_a_plain_http_url(url: str) -> None:
    with pytest.raises(ValidationError, match="api_url"):
        settings(api_url=url)


def test_plain_http_to_a_remote_api_needs_explicit_consent() -> None:
    with pytest.raises(ValidationError, match="API_ALLOW_INSECURE_HTTP"):
        settings(api_url="http://gateway.example:8000")

    allowed = settings(api_url="http://gateway.example:8000", api_allow_insecure_http=True)
    assert allowed.api_url == "http://gateway.example:8000"
    assert settings(api_url="https://gateway.example").api_url == "https://gateway.example"


def test_validation_errors_name_variables_but_never_echo_values() -> None:
    with pytest.raises(ValidationError) as excinfo:
        settings(mqtt_port="secret-looking-value", log_format="secret-format")

    message = format_validation_error(excinfo.value)
    assert f"{ENV_PREFIX}MQTT_PORT" in message
    assert f"{ENV_PREFIX}LOG_FORMAT" in message
    assert "secret-looking-value" not in message
    assert "secret-format" not in message


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        ("localhost", True),
        ("LOCALHOST", True),
        ("127.0.0.1", True),
        ("127.1.2.3", True),
        ("::1", True),
        ("[::1]", True),
        ("192.168.1.10", False),
        ("broker.example", False),
    ],
)
def test_loopback_hosts_are_recognized(host: str, loopback: bool) -> None:
    assert is_loopback_host(host) is loopback
