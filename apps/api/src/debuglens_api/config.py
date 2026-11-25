"""Environment-based configuration for the API service.

Settings are read from environment variables prefixed with ``DEBUGLENS_API_``
and, for local development convenience, from an optional ``.env`` file in the
current working directory. Every variable is documented in ``.env.example``.
"""

import functools
from pathlib import Path
from typing import Annotated, Final, Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from debuglens import EventKind

ENV_PREFIX: Final = "DEBUGLENS_API_"

Environment = Literal["development", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogFormat = Literal["json", "console"]

DEVELOPMENT_CORS_ALLOWED_ORIGINS: Final[tuple[str, ...]] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)
"""Origins of the Vite development server, allowed by default in development only."""

_DEFAULT_PORTS: Final = {"http": 80, "https": 443}


class Settings(BaseSettings):
    """Runtime settings of the API service.

    Attributes:
        environment: ``development`` enables developer conveniences (CORS for
            the Vite dev server, interactive API docs). ``production`` disables
            them unless they are configured explicitly.
        host: Network interface the server binds to. Loopback by default.
        port: TCP port the server listens on.
        log_level: Minimum level of emitted log records.
        log_format: ``json`` (one JSON object per line) or ``console`` (text).
        cors_allowed_origins: Explicit CORS allowlist. ``None`` (unset) means
            "use the environment default"; an empty value disables CORS.
        api_docs_enabled: Serve ``/api/docs`` and ``/api/openapi.json``.
            ``None`` (unset) means "enabled in development only".
        data_dir: Directory of the SQLite database with registered devices
            and ingested events. Relative paths are resolved against the
            working directory.
        ingest_rate_limit_per_minute: Ingestion requests each device may make
            per minute; bursts of up to a sixth of this are allowed.
        retention_days_telemetry: Days to keep telemetry events, counted from
            their receipt. ``None`` (unset) keeps them.
        retention_days_log: Days to keep log events. ``None`` keeps them.
        retention_days_security: Days to keep security events. ``None`` keeps
            them.
    """

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    environment: Environment = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: LogLevel = "INFO"
    log_format: LogFormat = "json"
    cors_allowed_origins: Annotated[tuple[str, ...] | None, NoDecode] = None
    api_docs_enabled: bool | None = None
    data_dir: Path = Path("data")
    ingest_rate_limit_per_minute: int = Field(default=120, ge=1, le=100_000)
    retention_days_telemetry: int | None = Field(default=None, ge=1, le=36_500)
    retention_days_log: int | None = Field(default=None, ge=1, le=36_500)
    retention_days_security: int | None = Field(default=None, ge=1, le=36_500)

    @field_validator("environment", "log_format", mode="before")
    @classmethod
    def _normalize_lowercase(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_uppercase(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _split_comma_separated(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(item.strip() for item in value.split(",") if item.strip())
        return value

    @field_validator("cors_allowed_origins")
    @classmethod
    def _validate_origins(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if value is None:
            return None
        return tuple(normalize_cors_origin(origin) for origin in value)

    @property
    def resolved_cors_allowed_origins(self) -> tuple[str, ...]:
        """The CORS allowlist in effect after applying environment defaults."""
        if self.cors_allowed_origins is not None:
            return self.cors_allowed_origins
        if self.environment == "development":
            return DEVELOPMENT_CORS_ALLOWED_ORIGINS
        return ()

    @property
    def resolved_api_docs_enabled(self) -> bool:
        """Whether the interactive API documentation is served."""
        if self.api_docs_enabled is not None:
            return self.api_docs_enabled
        return self.environment == "development"

    @property
    def database_path(self) -> Path:
        """The SQLite database holding registered devices and ingested events."""
        return self.data_dir / "debuglens.sqlite3"

    @property
    def retention_days(self) -> dict[EventKind, int]:
        """Days to keep events, for each kind that has a retention period."""
        configured = {
            EventKind.TELEMETRY: self.retention_days_telemetry,
            EventKind.LOG: self.retention_days_log,
            EventKind.SECURITY: self.retention_days_security,
        }
        return {kind: days for kind, days in configured.items() if days is not None}


def normalize_cors_origin(origin: str) -> str:
    """Validate a CORS origin and return its canonical ``scheme://host[:port]`` form.

    Wildcards are always rejected: every allowed origin must be listed
    explicitly (docs/security/baseline.md).

    Raises:
        ValueError: If ``origin`` is not a single explicit http(s) origin.
    """
    if "*" in origin:
        raise ValueError(
            f"wildcard CORS origins are not allowed ({origin!r}); "
            "list each approved origin explicitly"
        )
    parts = urlsplit(origin)
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        raise ValueError(
            f"invalid CORS origin {origin!r}: expected scheme://host[:port] "
            "with an http or https scheme"
        )
    if parts.path or parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError(
            f"invalid CORS origin {origin!r}: an origin must not contain a path, "
            "query, fragment, or credentials (remove any trailing '/')"
        )
    try:
        port = parts.port
    except ValueError as error:
        raise ValueError(f"invalid CORS origin {origin!r}: {error}") from error
    host = parts.hostname.lower()
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    if port is None or port == _DEFAULT_PORTS[parts.scheme]:
        return f"{parts.scheme}://{host}"
    return f"{parts.scheme}://{host}:{port}"


def format_validation_error(error: ValidationError) -> str:
    """Describe invalid settings in terms of the environment variables to fix.

    Input values are deliberately not echoed, so future secret-bearing settings
    cannot leak into terminals or logs.
    """
    lines = ["Invalid DebugLens API configuration:"]
    for issue in error.errors(include_url=False, include_input=False):
        field = str(issue["loc"][0]) if issue["loc"] else "settings"
        lines.append(f"  {ENV_PREFIX}{field.upper()}: {issue['msg']}")
    lines.append("See .env.example for the supported variables and their formats.")
    return "\n".join(lines)


@functools.cache
def get_settings() -> Settings:
    """Load settings from the environment once per process."""
    return Settings()
