"""Alembic environment.

The database URL is taken from the environment variable ``DATABASE_URL``
(``postgresql+psycopg://<user>:<password>@<host>:<port>/<database>``); it is
never written into the repository.  ``alembic.ini`` therefore has no
``sqlalchemy.url``.
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import crm.models  # noqa: E402,F401  (registers every ORM table on Base.metadata)
from crm.migrations.helpers import TRGM_INDEX_SKIP_ENV_VAR, trgm_index_disabled  # noqa: E402
from crm.shared.base import Base  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

#: Tables that belong to other tickets.  This project does not model them, so
#: a drift check must ignore them instead of asking for a drop:
#: ``crm_interaction`` is created by the interaction ticket, and only its
#: ``lead_id`` foreign key is managed here.
EXCLUDED_TABLES = ("crm_interaction",)

#: Indexes that exist only when the server ships pg_trgm.  They are compared
#: normally, except for a test run that pinned them off through the switch.
STAYS_WITH_THE_MIGRATION = (
    ("ix_crm_lead_company_name_trgm", "ix_crm_lead_company_name_prefix")
    if trgm_index_disabled()
    else ()
)


def _database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set; export DATABASE_URL="
            "postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME before running alembic"
        )
    return url


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of connecting (``alembic upgrade --sql``)."""

    _configure(
        url=_database_url(),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def _include_object(obj, name, type_, reflected, compare_to) -> bool:
    """Keep tables and indexes owned by this ticket in the comparison."""

    if type_ == "table" and reflected and name in EXCLUDED_TABLES:
        return False
    table = getattr(obj, "table", None)
    table = getattr(table, "name", None)
    if type_ == "index" and reflected and table in EXCLUDED_TABLES:
        return False
    # The company-name indexes are created by revision 0001 and need pg_trgm.
    # A test run on a server without contrib pins them off (the switch is off
    # by default and no deployment sets it); the comparison then skips exactly
    # those two names, on both sides, so their absence cannot be mistaken for
    # drift and cannot hide drift in the rest of the schema either.
    if STAYS_WITH_THE_MIGRATION and name in STAYS_WITH_THE_MIGRATION:
        return False
    return True

def _configure(**options) -> None:
    context.configure(
        target_metadata=target_metadata,
        include_object=_include_object,
        compare_type=True,
        compare_server_default=True,
        include_schemas=False,
        **options,
    )


def run_migrations_online() -> None:
    """Run migrations against the target database."""

    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        _configure(connection=connection)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()