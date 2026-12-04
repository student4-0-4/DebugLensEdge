"""Environment-based configuration for the API service.

Settings are read from environment variables prefixed with ``DEBUGLENS_API_``
and, for local development convenience, from an optional ``.env`` file in the
current working directory. Every variable is documented in ``.env.example``.
"""

import functools
import ipaddress
from pathlib import Path
from typing import Annotated, Final, Literal, Self
from urllib.parse import parse_qsl, urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    EnvSettingsSource,
    NoDecode,
    SettingsConfigDict,
)

from debuglens import EventKind

ENV_PREFIX: Final = "DEBUGLENS_API_"

CLIENT_VARIABLES: Final = frozenset({"DEBUGLENS_API_URL"})
"""Variables with the API's prefix that other programs read, not the API.

The simulator and the examples find the API through ``DEBUGLENS_API_URL``, so
it is often set in the shell that starts the API too.
"""

Environment = Literal["development", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogFormat = Literal["json", "console"]
StorageBackend = Literal["sqlite", "postgresql"]
AiProviderName = Literal["ollama", "anthropic"]

DEFAULT_OLLAMA_URL: Final = "http://127.0.0.1:11434"
"""Where Ollama listens by default: this machine only."""

DEFAULT_ANTHROPIC_URL: Final = "https://api.anthropic.com"
"""Anthropic's API."""

DEFAULT_ANTHROPIC_MODEL: Final = "claude-opus-5-5"
"""The Claude model asked unless ``DEBUGLENS_API_AI_MODEL`` names another."""

_MAX_MODEL_NAME_LENGTH: Final = 200

POSTGRESQL_URL_SCHEMES: Final = frozenset({"postgresql", "postgres"})
_POSTGRESQL_SECRET_PARAMETERS: Final = frozenset({"password", "sslpassword"})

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
            working directory. Unused when ``postgresql_url`` is set.
        postgresql_url: Store everything in this PostgreSQL database instead
            of SQLite (ADR-011), as a ``postgresql://user@host:port/dbname``
            URL that names the host and contains no password. ``None``
            (unset) keeps SQLite.
        postgresql_password: Password for ``postgresql_url``, unless a
            PostgreSQL password file provides it. Never logged.
        postgresql_allow_insecure: Allow a connection to a PostgreSQL server
            on another machine that does not verify the server's TLS
            certificate (an explicit ``sslmode`` weaker than ``verify-ca``).
        rules_dir: Directory of detection rule files (``*.toml``, ADR-012).
            ``None`` (unset) evaluates no rules.
        correlation_window_seconds: Findings of one device whose activity is
            at most this many seconds apart belong to one incident (ADR-013).
        ingest_rate_limit_per_minute: Ingestion requests each device may make
            per minute; bursts of up to a sixth of this are allowed.
        otlp_enabled: Accept OpenTelemetry log records over OTLP/HTTP at
            ``/api/v1/otlp/v1/logs`` (ADR-018), from devices with a device
            token.
        retention_days_telemetry: Days to keep telemetry events, counted from
            their receipt. ``None`` (unset) keeps them.
        retention_days_log: Days to keep log events. ``None`` keeps them.
        retention_days_security: Days to keep security events. ``None`` keeps
            them.
        audit_retention_days: Days to keep audit log entries (ADR-016).
            ``None`` (unset) keeps them.
        ai_provider: The AI provider that analyzes incidents when an operator
            asks (ADR-015): ``ollama`` (a model on an Ollama server the
            operator runs) or ``anthropic`` (Claude, a remote service).
            ``None`` (unset) keeps AI analysis off.
        ai_model: The model to ask. Required for ``ollama``; ``anthropic``
            asks :data:`DEFAULT_ANTHROPIC_MODEL` unless this names another.
        ai_ollama_url: The Ollama server; :data:`DEFAULT_OLLAMA_URL` when unset.
        ai_anthropic_url: Anthropic's API, or a gateway in front of it;
            :data:`DEFAULT_ANTHROPIC_URL` when unset.
        ai_anthropic_api_key: The API key for ``anthropic``. Never logged.
        ai_timeout_seconds: How long to wait for a provider's answer.
        ai_allow_insecure: Allow a provider URL on another machine that uses
            plain HTTP instead of HTTPS.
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
    postgresql_url: str | None = None
    postgresql_password: SecretStr | None = None
    postgresql_allow_insecure: bool = False
    rules_dir: Path | None = None
    correlation_window_seconds: int = Field(default=1800, ge=60, le=86_400)
    ingest_rate_limit_per_minute: int = Field(default=120, ge=1, le=100_000)
    otlp_enabled: bool = True
    retention_days_telemetry: int | None = Field(default=None, ge=1, le=36_500)
    retention_days_log: int | None = Field(default=None, ge=1, le=36_500)
    retention_days_security: int | None = Field(default=None, ge=1, le=36_500)
    audit_retention_days: int | None = Field(default=None, ge=1, le=36_500)
    ai_provider: AiProviderName | None = None
    ai_model: str | None = None
    ai_ollama_url: str | None = None
    ai_anthropic_url: str | None = None
    ai_anthropic_api_key: SecretStr | None = None
    ai_timeout_seconds: int = Field(default=300, ge=10, le=3600)
    ai_allow_insecure: bool = False

    @field_validator("environment", "log_format", "ai_provider", mode="before")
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

    @field_validator(
        "postgresql_url",
        "postgresql_password",
        "rules_dir",
        "ai_provider",
        "ai_model",
        "ai_ollama_url",
        "ai_anthropic_url",
        "ai_anthropic_api_key",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # An empty assignment, as in a copied .env.example, configures nothing.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("postgresql_url")
    @classmethod
    def _validate_postgresql_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        check_postgresql_url(value)
        return value

    @field_validator("ai_model")
    @classmethod
    def _validate_model_name(cls, value: str | None) -> str | None:
        return None if value is None else check_model_name(value)

    @field_validator("ai_ollama_url", "ai_anthropic_url")
    @classmethod
    def _validate_provider_url(cls, value: str | None) -> str | None:
        return None if value is None else normalize_provider_url(value)

    @model_validator(mode="after")
    def _check_postgresql_settings(self) -> Self:
        if self.postgresql_url is None and (
            self.postgresql_password is not None or self.postgresql_allow_insecure
        ):
            raise ValueError(
                f"{ENV_PREFIX}POSTGRESQL_PASSWORD and {ENV_PREFIX}POSTGRESQL_ALLOW_INSECURE "
                f"only apply together with {ENV_PREFIX}POSTGRESQL_URL"
            )
        return self

    @model_validator(mode="after")
    def _check_ai_settings(self) -> Self:
        provider = self.ai_provider
        if provider != "ollama" and self.ai_ollama_url is not None:
            raise ValueError(
                f"{ENV_PREFIX}AI_OLLAMA_URL only applies with {ENV_PREFIX}AI_PROVIDER=ollama"
            )
        if provider != "anthropic" and (
            self.ai_anthropic_url is not None or self.ai_anthropic_api_key is not None
        ):
            raise ValueError(
                f"{ENV_PREFIX}AI_ANTHROPIC_URL and {ENV_PREFIX}AI_ANTHROPIC_API_KEY only apply "
                f"with {ENV_PREFIX}AI_PROVIDER=anthropic"
            )
        if provider is None and (self.ai_model is not None or self.ai_allow_insecure):
            raise ValueError(
                f"{ENV_PREFIX}AI_MODEL and {ENV_PREFIX}AI_ALLOW_INSECURE only apply together "
                f"with {ENV_PREFIX}AI_PROVIDER"
            )
        if provider == "ollama" and self.ai_model is None:
            raise ValueError(
                f"{ENV_PREFIX}AI_MODEL is required with {ENV_PREFIX}AI_PROVIDER=ollama: the "
                "name of a model pulled into Ollama, such as llama3.2"
            )
        if provider == "anthropic" and self.ai_anthropic_api_key is None:
            raise ValueError(
                f"{ENV_PREFIX}AI_ANTHROPIC_API_KEY is required with "
                f"{ENV_PREFIX}AI_PROVIDER=anthropic"
            )
        url = self.resolved_ai_url
        if url is not None and not self.ai_allow_insecure and sends_plain_http_elsewhere(url):
            raise ValueError(
                "the AI provider URL uses plain HTTP to another machine, which exposes "
                f"incident data on the network; use https, or set {ENV_PREFIX}AI_ALLOW_INSECURE"
                "=true on a network you trust completely"
            )
        return self

    @property
    def storage_backend(self) -> StorageBackend:
        """Where devices, operators, and events are stored."""
        return "sqlite" if self.postgresql_url is None else "postgresql"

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
    def resolved_ai_url(self) -> str | None:
        """The selected AI provider's base URL, after applying its default."""
        if self.ai_provider == "ollama":
            return self.ai_ollama_url or DEFAULT_OLLAMA_URL
        if self.ai_provider == "anthropic":
            return self.ai_anthropic_url or DEFAULT_ANTHROPIC_URL
        return None

    @property
    def resolved_ai_model(self) -> str | None:
        """The model the selected AI provider is asked, after applying its default."""
        if self.ai_provider == "anthropic":
            return self.ai_model or DEFAULT_ANTHROPIC_MODEL
        return self.ai_model if self.ai_provider == "ollama" else None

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


def check_model_name(name: str) -> str:
    """Validate an AI model name and return it without surrounding whitespace.

    Raises:
        ValueError: If ``name`` is empty, too long, or contains spaces or
            control characters.
    """
    name = name.strip()
    if (
        not name
        or len(name) > _MAX_MODEL_NAME_LENGTH
        or any(char.isspace() or not char.isprintable() for char in name)
    ):
        raise ValueError("must be a model name without spaces, such as llama3.2 or claude-opus-5-5")
    return name


def normalize_provider_url(url: str) -> str:
    """Validate an AI provider's base URL and return it without a trailing ``/``.

    Raises:
        ValueError: If ``url`` is not an http(s) URL naming a host, or contains
            credentials, a query, or a fragment.
    """
    url = url.strip()
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError as error:
        raise ValueError(f"is not a valid URL: {error}") from None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        raise ValueError(
            "must be an http or https URL that names a host, such as http://127.0.0.1:11434"
        )
    if parts.username is not None or parts.password is not None:
        raise ValueError("must not contain credentials")
    if parts.query or parts.fragment:
        raise ValueError("must not contain a query or a fragment")
    return url.rstrip("/")


def is_loopback_host(host: str) -> bool:
    """Whether ``host`` (a name or an address) means this machine."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def sends_plain_http_elsewhere(url: str) -> bool:
    """Whether ``url`` uses plain HTTP to a host other than this machine."""
    parts = urlsplit(url)
    return parts.scheme == "http" and not is_loopback_host(parts.hostname or "")


def check_postgresql_url(url: str) -> None:
    """Check that ``url`` can configure the PostgreSQL store.

    The URL must use the ``postgresql`` (or ``postgres``) scheme and name the
    server's host, in the URL or as a ``host`` parameter, so that libpq's
    ``PGHOST`` cannot redirect it. It must not contain a password: passwords
    come from ``DEBUGLENS_API_POSTGRESQL_PASSWORD`` or a PostgreSQL password
    file, so that the URL itself can be shown in messages and logs.

    Raises:
        ValueError: If ``url`` breaks one of these rules.
    """
    try:
        parts = urlsplit(url)
        parameters = parse_qsl(parts.query, keep_blank_values=True)
        has_password = parts.password is not None
    except ValueError as error:
        raise ValueError(f"is not a valid URL: {error}") from None
    if parts.scheme.lower() not in POSTGRESQL_URL_SCHEMES:
        raise ValueError(
            "must be a PostgreSQL URL, such as postgresql://debuglens@127.0.0.1:5432/debuglens"
        )
    if has_password or _POSTGRESQL_SECRET_PARAMETERS & {name for name, _ in parameters}:
        raise ValueError(
            f"must not contain a password; set {ENV_PREFIX}POSTGRESQL_PASSWORD or use a "
            "PostgreSQL password file instead"
        )
    if not parts.hostname and not any(name == "host" and value for name, value in parameters):
        raise ValueError(
            "must name the database server, such as postgresql://debuglens@127.0.0.1/debuglens"
        )
    if parts.fragment:
        raise ValueError("must not contain a fragment ('#...')")


def format_validation_error(error: ValidationError) -> str:
    """Describe invalid settings in terms of the environment variables to fix.

    Input values are deliberately not echoed, so secret-bearing settings such
    as the PostgreSQL password cannot leak into terminals or logs.
    """
    lines = ["Invalid DebugLens API configuration:"]
    for issue in error.errors(include_url=False, include_input=False, include_context=False):
        field = str(issue["loc"][0]) if issue["loc"] else ""
        name = f"{ENV_PREFIX}{field.upper()}" if field else "settings"
        lines.append(f"  {name}: {issue['msg']}")
    lines.append("See .env.example for the supported variables and their formats.")
    return "\n".join(lines)


@functools.cache
def get_settings() -> Settings:
    """Load settings from the environment once per process."""
    return Settings()


def unknown_variables() -> list[str]:
    """Name the ``DEBUGLENS_API_*`` variables that are not settings of the API.

    Settings ignores variables it does not know, in the environment and in
    ``.env`` alike, so a misspelled name leaves its setting at the default
    without a word. The names are read through the same pydantic-settings
    sources as Settings, compared without regard to case as Settings compares
    them, and :data:`CLIENT_VARIABLES` are not reported.

    Returns:
        The unknown names in capitals, sorted; never their values, which may be
        secrets.
    """
    known = {f"{ENV_PREFIX}{name}".lower() for name in Settings.model_fields}
    known.update(name.lower() for name in CLIENT_VARIABLES)
    prefix = ENV_PREFIX.lower()
    names: set[str] = set()
    for source in (EnvSettingsSource(Settings), DotEnvSettingsSource(Settings)):
        names.update(name.lower() for name in source.env_vars)
    return sorted(name.upper() for name in names if name.startswith(prefix) and name not in known)
