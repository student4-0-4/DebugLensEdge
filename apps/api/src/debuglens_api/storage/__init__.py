"""Persistence ports and adapters.

The service talks to storage only through the protocols in
:mod:`debuglens_api.storage.base`. There are two adapters: SQLite
(:mod:`debuglens_api.storage.sqlite`, the default) and PostgreSQL
(:mod:`debuglens_api.storage.postgresql`, with the ``postgresql`` extra).
:mod:`debuglens_api.storage.factory` opens the one the settings select.
"""
