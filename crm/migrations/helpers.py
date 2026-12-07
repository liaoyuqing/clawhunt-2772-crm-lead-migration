"""Small helpers shared by every revision file."""

from __future__ import annotations

import os

from alembic import op

#: Schema the pg_trgm extension is installed into (never ``public``).
PG_TRGM_SCHEMA = "trgm"

#: Raised (and printed by `alembic upgrade`) when the server cannot supply
#: the extension.  "%" is escaped because psycopg formats the message.
PG_TRGM_MISSING = (
    "pg_trgm extension is not available on this PostgreSQL server. "
    "Install the contrib package (postgresql-<version>-contrib) or use a "
    "PostgreSQL build that ships contrib, then run the upgrade again: the "
    "company-name trigram index is part of this migration and is not "
    "silently replaced by a weaker index."
)

#: Name of the FK that links crm_interaction.lead_id to crm_lead.id.
INTERACTION_LEAD_FK = "fk_crm_interaction_lead_id_crm_lead"
#: Comment written on crm_interaction.lead_id by this migration.
LEAD_ID_COMMENT = "CRM lead this interaction belongs to (see crm_lead)"


#: Opt-out used *only* by the test suite of a server without contrib.  It
#: pins the two company-name index statements off so the rest of the DDL can
#: still be exercised on such a server; unset, empty, "0", "true" and every
#: other value keep the default (indexes created), only the literal "1"
#: disables them.
TRGM_INDEX_SKIP_ENV_VAR = "CRM_LEAD_TEST_SKIP_TRGM_INDEX"


def trgm_index_disabled() -> bool:
    """True only when the environment holds the literal value ``"1"``."""

    return os.environ.get(TRGM_INDEX_SKIP_ENV_VAR) == "1"


def extension_available(name: str) -> bool:
    """True when the server ships the extension ``name``."""

    conn = op.get_bind()
    row = conn.exec_driver_sql(
        "SELECT 1 FROM pg_available_extensions WHERE name = %s", (name,)
    ).first()
    return row is not None


def require_pg_trgm() -> None:
    """Install pg_trgm into its own schema, or stop the upgrade.

    The extension is deliberately *not* installed in ``public``: business
    queries keep their default search_path and the fuzzy ``%`` operator never
    becomes an ambient operator of application SQL.  The trigram index is part
    of the contract, so a server that cannot provide the extension fails the
    upgrade with an actionable message instead of quietly creating a weaker
    index under the same name.

    The test-only switch (``CRM_LEAD_TEST_SKIP_TRGM_INDEX``, never set in CI or
    production) skips the install and the two index statements on a server that
    has no contrib package, so the rest of the DDL can still be exercised; every
    case that turns the switch on asserts the two indexes are absent.  Without
    the switch the upgrade stops here, before the table is created, and leaves
    nothing behind.
    """

    if not extension_available("pg_trgm"):
        if trgm_index_disabled():
            # Test-only path (never set in CI or production): the server has no
            # contrib package, so neither the extension nor the two index
            # statements that need it are created.  The callers that turn the
            # switch on assert the indexes are absent afterwards.
            return
        # The switch never relaxes the requirement: the project ships the
        # trigram index with the migration, and the test suite of a server
        # without contrib pins off only the two *index statements* through
        # the environment.  A production run therefore stops here, before
        # the table is created, and leaves no half-built schema behind.
        raise RuntimeError(PG_TRGM_MISSING)
    conn = op.get_bind()
    conn.exec_driver_sql(f"CREATE SCHEMA IF NOT EXISTS {PG_TRGM_SCHEMA}")
    conn.exec_driver_sql(
        f"CREATE EXTENSION IF NOT EXISTS pg_trgm SCHEMA {PG_TRGM_SCHEMA}"
    )
    trgm_opclass()  # raises when the extension landed without its operator class


def trgm_opclass() -> str:
    """``gin_trgm_ops`` resolved through the current search_path."""

    conn = op.get_bind()
    installed = conn.exec_driver_sql(
        "SELECT 1 FROM pg_opclass op JOIN pg_namespace n ON n.oid = op.opcnamespace"
        " WHERE op.opcname = 'gin_trgm_ops' AND n.nspname = %s",
        (PG_TRGM_SCHEMA,),
    ).first()
    if installed is None:
        raise RuntimeError("pg_trgm is installed but gin_trgm_ops cannot be resolved")
    return f"{PG_TRGM_SCHEMA}.gin_trgm_ops"


def capture_interaction_comments() -> tuple[str | None, str | None]:
    """Snapshot of the comments that downgrade() has to restore.

    Called by revision 0001 *before* it touches ``crm_interaction.lead_id``,
    so the table comment and the column comment of a table owned by another
    ticket come back exactly as they were found on downgrade.  Returns
    ``(None, None)`` when ``crm_interaction`` does not exist yet.
    """

    row = op.get_bind().exec_driver_sql(
        "SELECT obj_description('crm_interaction'::regclass, 'pg_class'),"
        "       col_description('crm_interaction'::regclass,"
        "         (SELECT attnum FROM pg_attribute"
        "          WHERE attrelid = 'crm_interaction'::regclass AND attname = 'lead_id'))"
    ).first()
    return (row[0], row[1]) if row else (None, None)


def restore_interaction_comments(captured: tuple[str | None, str | None]) -> None:
    """Put back the comments captured by :func:`capture_interaction_comments`."""

    def _literal(value: str | None) -> str:
        if value is None:
            return "NULL"
        return "'" + value.replace("'", "''") + "'"

    conn = op.get_bind()
    conn.exec_driver_sql(
        f"COMMENT ON COLUMN crm_interaction.lead_id IS {_literal(captured[1])}"
    )
    conn.exec_driver_sql(f"COMMENT ON TABLE crm_interaction IS {_literal(captured[0])}")