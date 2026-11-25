"""Opening the storage backend that the settings select (ADR-011)."""

from debuglens_api.config import Settings
from debuglens_api.storage.base import Store, StoreError
from debuglens_api.storage.sqlite import SqliteStore


def describe_store(settings: Settings) -> str:
    """Where the selected store keeps its data, for messages and logs.

    The SQLite database file, or the PostgreSQL URL, which never contains a
    password (:func:`debuglens_api.config.check_postgresql_url`).
    """
    if settings.postgresql_url is None:
        return str(settings.database_path.resolve())
    return settings.postgresql_url


def open_store(settings: Settings) -> Store:
    """Open the store that ``settings`` select: SQLite unless a PostgreSQL URL is set.

    Raises:
        StoreError: If the store cannot be opened, or PostgreSQL is selected
            but the ``postgresql`` extra is not installed.
    """
    if settings.postgresql_url is None:
        return SqliteStore.open(settings.database_path)
    try:
        # Imported only when selected: psycopg is an optional dependency.
        from debuglens_api.storage.postgresql import PostgresqlStore  # noqa: PLC0415
    except ImportError as error:
        raise StoreError(
            "PostgreSQL support is not installed: install debuglens-api[postgresql], or "
            f"unset DEBUGLENS_API_POSTGRESQL_URL to use SQLite ({error})"
        ) from error
    password = settings.postgresql_password
    return PostgresqlStore.open(
        settings.postgresql_url,
        password=None if password is None else password.get_secret_value(),
        allow_insecure=settings.postgresql_allow_insecure,
    )
