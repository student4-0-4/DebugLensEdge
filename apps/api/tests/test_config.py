"""Environment-based configuration and its safety rules."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from debuglens_api.config import (
    CLIENT_VARIABLES,
    DEVELOPMENT_CORS_ALLOWED_ORIGINS,
    Settings,
    format_validation_error,
    normalize_cors_origin,
    unknown_variables,
)


def test_defaults_are_safe_for_local_development() -> None:
    settings = Settings()

    assert settings.environment == "development"
    assert settings.host == "127.0.0.1"  # loopback only, never all interfaces
    assert settings.port == 8000
    assert settings.log_level == "INFO"
    assert settings.log_format == "json"
    assert settings.resolved_cors_allowed_origins == DEVELOPMENT_CORS_ALLOWED_ORIGINS
    assert settings.resolved_api_docs_enabled is True


def test_production_disables_development_conveniences() -> None:
    settings = Settings(environment="production")

    assert settings.resolved_cors_allowed_origins == ()
    assert settings.resolved_api_docs_enabled is False


def test_values_are_read_from_prefixed_environment_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_ENVIRONMENT", "Production")
    monkeypatch.setenv("DEBUGLENS_API_PORT", "9000")
    monkeypatch.setenv("DEBUGLENS_API_LOG_LEVEL", "debug")
    monkeypatch.setenv("DEBUGLENS_API_LOG_FORMAT", "console")
    monkeypatch.setenv(
        "DEBUGLENS_API_CORS_ALLOWED_ORIGINS", "https://a.example, https://b.example:8443"
    )
    monkeypatch.setenv("DEBUGLENS_API_API_DOCS_ENABLED", "true")

    settings = Settings()

    assert settings.environment == "production"
    assert settings.port == 9000
    assert settings.log_level == "DEBUG"
    assert settings.log_format == "console"
    assert settings.resolved_cors_allowed_origins == (
        "https://a.example",
        "https://b.example:8443",
    )
    assert settings.resolved_api_docs_enabled is True


def test_values_are_read_from_a_dotenv_file_in_the_working_directory() -> None:
    # The autouse fixture runs every test in an empty temporary directory.
    Path(".env").write_text("DEBUGLENS_API_PORT=9100\nUNRELATED_SETTING=ignored\n", "utf-8")

    assert Settings().port == 9100


def test_an_empty_origin_list_disables_cors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEBUGLENS_API_CORS_ALLOWED_ORIGINS", "")

    assert Settings().resolved_cors_allowed_origins == ()


@pytest.mark.parametrize("origin", ["*", "http://*.example.com", "https://*"])
def test_wildcard_origins_are_rejected(origin: str) -> None:
    with pytest.raises(ValidationError, match="wildcard"):
        Settings(cors_allowed_origins=(origin,))


@pytest.mark.parametrize(
    "origin",
    [
        "localhost:5173",
        "ftp://example.com",
        "http://",
        "http://example.com/",
        "http://example.com/dashboard",
        "http://example.com?debug=1",
        "http://example.com#top",
        "http://user:secret@example.com",
        "http://example.com:99999",
    ],
)
def test_malformed_origins_are_rejected(origin: str) -> None:
    with pytest.raises(ValidationError, match="CORS origin"):
        Settings(cors_allowed_origins=(origin,))


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("HTTP://LocalHost:5173", "http://localhost:5173"),
        ("https://example.com:443", "https://example.com"),
        ("http://example.com:80", "http://example.com"),
        ("http://[::1]:5173", "http://[::1]:5173"),
    ],
)
def test_origins_are_normalized_to_browser_form(origin: str, expected: str) -> None:
    assert normalize_cors_origin(origin) == expected


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("port", 0),
        ("port", 65536),
        ("log_level", "VERBOSE"),
        ("environment", "staging"),
        ("log_format", "xml"),
    ],
)
def test_invalid_values_are_rejected(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({field: value})


def test_validation_errors_name_the_environment_variable_without_echoing_values() -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings.model_validate({"port": "not-a-port-secret"})

    message = format_validation_error(excinfo.value)

    assert "DEBUGLENS_API_PORT" in message
    assert "not-a-port-secret" not in message


# -- PostgreSQL storage (ADR-011) ---------------------------------------------


def test_sqlite_is_the_default_storage() -> None:
    settings = Settings()

    assert settings.storage_backend == "sqlite"
    assert settings.postgresql_url is None
    assert settings.postgresql_password is None


def test_a_postgresql_url_selects_postgresql(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "DEBUGLENS_API_POSTGRESQL_URL", " postgresql://debuglens@db.example.com:5432/debuglens "
    )
    monkeypatch.setenv("DEBUGLENS_API_POSTGRESQL_PASSWORD", "password-canary")

    settings = Settings()

    assert settings.storage_backend == "postgresql"
    assert settings.postgresql_url == "postgresql://debuglens@db.example.com:5432/debuglens"
    assert settings.postgresql_password is not None
    assert settings.postgresql_password.get_secret_value() == "password-canary"
    assert "password-canary" not in repr(settings)


def test_empty_postgresql_settings_keep_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEBUGLENS_API_POSTGRESQL_URL", "")
    monkeypatch.setenv("DEBUGLENS_API_POSTGRESQL_PASSWORD", " ")

    assert Settings().storage_backend == "sqlite"


@pytest.mark.parametrize(
    "url",
    [
        "postgres://debuglens@db.example.com/debuglens",
        "postgresql:///debuglens?host=/var/run/postgresql",
        "postgresql://debuglens@%2Fvar%2Frun%2Fpostgresql/debuglens",
        "postgresql://debuglens@db1.example.com:5432,db2.example.com:5433/debuglens",
        "postgresql://debuglens@[::1]:5432/debuglens?sslmode=verify-full&sslrootcert=system",
    ],
)
def test_postgresql_urls_are_accepted(url: str) -> None:
    assert Settings(postgresql_url=url).postgresql_url == url


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("mysql://debuglens@db.example.com/debuglens", "must be a PostgreSQL URL"),
        ("db.example.com:5432", "must be a PostgreSQL URL"),
        (
            "postgresql://debuglens:password-canary@db.example.com/debuglens",
            "must not contain a password",
        ),
        ("postgresql://debuglens:@db.example.com/debuglens", "must not contain a password"),
        (
            "postgresql://debuglens@db.example.com/debuglens?password=password-canary",
            "must not contain a password",
        ),
        (
            "postgresql://debuglens@db.example.com/debuglens?sslpassword=password-canary",
            "must not contain a password",
        ),
        ("postgresql:///debuglens", "must name the database server"),
        ("postgresql://debuglens@/debuglens", "must name the database server"),
        ("postgresql://debuglens@db.example.com/debuglens#password-canary", "fragment"),
    ],
)
def test_unsuitable_postgresql_urls_are_rejected_without_echoing_them(
    url: str, reason: str
) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(postgresql_url=url)

    message = format_validation_error(excinfo.value)

    assert "DEBUGLENS_API_POSTGRESQL_URL" in message
    assert reason in message
    assert "password-canary" not in message


@pytest.mark.parametrize(
    ("field", "value"),
    [("postgresql_password", "password-canary"), ("postgresql_allow_insecure", True)],
)
def test_postgresql_options_need_a_postgresql_url(field: str, value: object) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings.model_validate({field: value})

    message = format_validation_error(excinfo.value)

    assert "only apply together with DEBUGLENS_API_POSTGRESQL_URL" in message
    assert message.splitlines()[1].startswith("  settings: ")
    assert "password-canary" not in message


def test_misspelled_variables_are_named_from_the_environment_and_env_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DEBUGLENS_API_RULES_IR", "examples/rules")
    lines = ["DEBUGLENS_API_PORT=8001", "debuglens_api_data_dri=data", "OTHER=1"]
    (tmp_path / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert unknown_variables() == ["DEBUGLENS_API_DATA_DRI", "DEBUGLENS_API_RULES_IR"]


def test_settings_and_variables_of_other_programs_are_not_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEBUGLENS_API_PORT", "8001")
    monkeypatch.setenv("DEBUGLENS_API_AI_ANTHROPIC_API_KEY", "not-a-real-key")
    monkeypatch.setenv("DEBUGLENS_API_URL", "http://127.0.0.1:8001")  # the simulator's
    monkeypatch.setenv("VITE_DEBUGLENS_API_BASE_URL", "http://127.0.0.1:8001")
    monkeypatch.setenv("DEBUGLENS_BRIDGE_TOKENS_FILE", "tokens.toml")

    assert unknown_variables() == []
    assert set(CLIENT_VARIABLES).isdisjoint(
        f"DEBUGLENS_API_{name.upper()}" for name in Settings.model_fields
    )
