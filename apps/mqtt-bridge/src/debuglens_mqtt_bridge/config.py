"""Environment-based configuration for the MQTT bridge.

Settings are read from environment variables prefixed with
``DEBUGLENS_BRIDGE_`` and, for local development convenience, from an optional
``.env`` file in the current working directory. Every variable is documented in
``.env.example``.
"""

import functools
import ipaddress
from pathlib import Path
from typing import Final, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_PREFIX: Final = "DEBUGLENS_BRIDGE_"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogFormat = Literal["json", "console"]

PLAIN_MQTT_PORT: Final = 1883
TLS_MQTT_PORT: Final = 8883


def is_loopback_host(host: str) -> bool:
    """Whether ``host`` names this machine (``localhost`` or a loopback address)."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


class BridgeSettings(BaseSettings):
    """Runtime settings of the MQTT bridge.

    Attributes:
        tokens_file: TOML file mapping device ids to their API tokens
            (required; see :mod:`debuglens_mqtt_bridge.tokens`).
        api_url: Base URL of the DebugLens API.
        api_allow_insecure_http: Allow plain HTTP to an API that is not on
            this machine, which exposes the device tokens on the network.
        mqtt_host: Host name or address of the MQTT broker.
        mqtt_port: Broker port. ``None`` means 8883 with TLS, 1883 without.
        mqtt_tls: Use TLS. ``None`` means "on unless the broker is on this
            machine and no CA file is configured".
        mqtt_ca_file: CA certificates (PEM) to verify the broker with, instead
            of the system trust store.
        mqtt_username: Username for the broker, if it requires one.
        mqtt_password: Password for the broker. Never logged.
        mqtt_client_id: Client id of the bridge's persistent session. Keep it
            stable: the broker keeps undelivered messages for this id.
        mqtt_topic_prefix: Topics are ``<prefix>/<device-id>/events``.
        log_level: Minimum level of emitted log records.
        log_format: ``json`` (one JSON object per line) or ``console`` (text).
    """

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    tokens_file: Path
    api_url: str = "http://127.0.0.1:8000"
    api_allow_insecure_http: bool = False
    mqtt_host: str = Field(default="127.0.0.1", min_length=1)
    mqtt_port: int | None = Field(default=None, ge=1, le=65535)
    mqtt_tls: bool | None = None
    mqtt_ca_file: Path | None = None
    mqtt_username: str | None = Field(default=None, min_length=1)
    mqtt_password: SecretStr | None = None
    mqtt_client_id: str = Field(default="debuglens-mqtt-bridge", min_length=1, max_length=128)
    mqtt_topic_prefix: str = "debuglens/v1"
    log_level: LogLevel = "INFO"
    log_format: LogFormat = "json"

    @field_validator("log_format", mode="before")
    @classmethod
    def _normalize_lowercase(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_uppercase(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("mqtt_host", "api_url", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("api_url")
    @classmethod
    def _validate_api_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("must be an absolute http or https URL, such as http://127.0.0.1:8000")
        if parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError("must not contain credentials, a query, or a fragment")
        return value

    @field_validator("mqtt_topic_prefix")
    @classmethod
    def _validate_topic_prefix(cls, value: str) -> str:
        if not value or value.startswith("/") or value.endswith("/"):
            raise ValueError(
                "must be a topic such as debuglens/v1, without a leading or trailing '/'"
            )
        if any(character in value for character in "+#\x00"):
            raise ValueError("must not contain the wildcards '+' or '#' or NUL characters")
        return value

    @field_validator("mqtt_client_id")
    @classmethod
    def _validate_client_id(cls, value: str) -> str:
        if "\x00" in value or value != value.strip():
            raise ValueError("must not contain NUL characters or surrounding whitespace")
        return value

    @model_validator(mode="after")
    def _check_combinations(self) -> Self:
        if self.mqtt_password is not None and self.mqtt_username is None:
            raise ValueError(
                f"{ENV_PREFIX}MQTT_PASSWORD requires {ENV_PREFIX}MQTT_USERNAME to be set as well"
            )
        if self.mqtt_ca_file is not None and self.mqtt_tls is False:
            raise ValueError(
                f"{ENV_PREFIX}MQTT_CA_FILE only applies to TLS connections; "
                f"remove it or set {ENV_PREFIX}MQTT_TLS=true"
            )
        api_host = urlsplit(self.api_url).hostname or ""
        if (
            urlsplit(self.api_url).scheme == "http"
            and not is_loopback_host(api_host)
            and not self.api_allow_insecure_http
        ):
            raise ValueError(
                f"{ENV_PREFIX}API_URL uses plain HTTP to another machine, which would expose "
                f"the device tokens; use https, or set {ENV_PREFIX}API_ALLOW_INSECURE_HTTP=true "
                "on a network you trust completely"
            )
        return self

    @property
    def resolved_mqtt_tls(self) -> bool:
        """Whether the connection to the broker uses TLS."""
        if self.mqtt_tls is not None:
            return self.mqtt_tls
        return self.mqtt_ca_file is not None or not is_loopback_host(self.mqtt_host)

    @property
    def resolved_mqtt_port(self) -> int:
        """The broker port in effect."""
        if self.mqtt_port is not None:
            return self.mqtt_port
        return TLS_MQTT_PORT if self.resolved_mqtt_tls else PLAIN_MQTT_PORT

    @property
    def topic_filter(self) -> str:
        """The subscription: every topic below the prefix."""
        return f"{self.mqtt_topic_prefix}/#"


def format_validation_error(error: ValidationError) -> str:
    """Describe invalid settings in terms of the environment variables to fix.

    Input values are deliberately not echoed, so secrets such as the broker
    password cannot leak into terminals or logs.
    """
    lines = ["Invalid DebugLens MQTT bridge configuration:"]
    for issue in error.errors(include_url=False, include_input=False, include_context=False):
        field = str(issue["loc"][0]) if issue["loc"] else ""
        name = f"{ENV_PREFIX}{field.upper()}" if field else "settings"
        lines.append(f"  {name}: {issue['msg']}")
    lines.append("See .env.example for the supported variables and their formats.")
    return "\n".join(lines)


@functools.cache
def get_settings() -> BridgeSettings:
    """Load settings from the environment once per process."""
    return BridgeSettings()
