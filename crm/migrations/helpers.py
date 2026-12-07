"""Small helpers shared by every revision file."""

from __future__ import annotations

from alembic import op

#: Schema the pg_trgm extension is installed into (never ``public``).
PG_TRGM_SCHEMA = "pg_trgm"

#: Name of the FK that links crm_interaction.lead_id to crm_lead.id.
INTERACTION_LEAD_FK = "fk_crm_interaction_lead_id_crm_lead"
#: Comment written on crm_interaction.lead_id by this migration.
LEAD_ID_COMMENT = "CRM lead this interaction belongs to (see crm_lead)"


def extension_available(name: str) -> bool:
    """True when the server ships the extension ``name``."""

    row = op.get_bind().exec_driver_sql(
        "SELECT 1 FROM pg_available_extensions WHERE name = %s", (name,)
    ).first()
    return row is not None


def ensure_pg_trgm() -> bool:
    """Install pg_trgm into its own schema when the server ships it.

    The extension is deliberately *not* installed in ``public``: business
    queries keep their default search_path and the fuzzy ``%`` operator never
    becomes an ambient operator of application SQL.  Returns False when the
    server does not ship pg_trgm; the caller then creates a B-tree index with
    exactly the same name, so the index name is stable across servers.
    """

    if not extension_available("pg_trgm"):
        return False
    conn = op.get_bind()
    conn.exec_driver_sql(f"CREATE SCHEMA IF NOT EXISTS {PG_TRGM_SCHEMA}")
    conn.exec_driver_sql(
        f"CREATE EXTENSION IF NOT EXISTS pg_trgm SCHEMA {PG_TRGM_SCHEMA}"
    )
    return True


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