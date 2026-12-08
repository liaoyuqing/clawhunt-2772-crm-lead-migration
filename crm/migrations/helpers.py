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

#: Ownership marker of the ``trgm`` schema.
#:
#: ``upgrade()`` writes it with ``COMMENT ON SCHEMA trgm`` right after it
#: creates the schema, and ``downgrade()`` reads it back in whatever process
#: runs the downgrade: a module-level flag would be lost between processes,
#: the catalog comment is not.  It is the only proof that *this migration*
#: created the schema and the extension, so a pre-installed extension --
#: in ``trgm`` or anywhere else -- is never dropped by a downgrade.
TRGM_SCHEMA_OWNER = "clawhunt-2772:s2-crm-005:created-by-0001_lead_table"

#: Actionable message for a pg_trgm that already lives in another schema.
PG_TRGM_ELSEWHERE = (
    "pg_trgm is already installed in schema \"%s\" (%s), not in \"%s\". "
    "This migration installs it into its own schema \"%s\" and manages the "
    "extension's lifecycle (downgrade removes what the upgrade created), so "
    "it stops instead of reusing or moving an extension it does not own. "
    "Move it first with: ALTER EXTENSION pg_trgm SET SCHEMA %s; "
    "then run the upgrade again."
)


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


def pg_trgm_installation() -> tuple[str, str] | None:
    """``(schema, comment)`` of the installed pg_trgm, or ``None``.

    ``pg_extension`` is asked, not ``pg_available_extensions``: the second
    catalog only says the files ship with the server, the first says the
    extension is installed and in which schema.
    """

    row = op.get_bind().exec_driver_sql(
        "SELECT n.nspname, COALESCE(obj_description(n.oid, 'pg_namespace'), '')"
        "  FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace"
        " WHERE e.extname = 'pg_trgm'"
    ).first()
    return (row[0], row[1]) if row else None


def require_pg_trgm() -> None:
    """Install pg_trgm into its own schema, or stop the upgrade.

    The extension is deliberately *not* installed in ``public``: business
    queries keep their default search_path and the fuzzy ``%`` operator never
    becomes an ambient operator of application SQL.  The trigram index is part
    of the contract, so a server that cannot provide the extension fails the
    upgrade with an actionable message instead of quietly creating a weaker
    index under the same name.

    Ownership is recorded, not guessed: an extension this migration creates
    is marked by :data:`TRGM_SCHEMA_OWNER` in the comment of the ``trgm``
    schema (the table itself is dropped first by ``downgrade``, the schema
    and the extension go with :func:`release_pg_trgm`).  An extension that
    was already installed in ``trgm`` is used as is and left alone by any
    downgrade; one installed in another schema stops the upgrade with the
    ``ALTER EXTENSION ... SET SCHEMA trgm`` hint.

    The test-only switch (``CRM_LEAD_TEST_SKIP_TRGM_INDEX``, never set in CI or
    production) skips the install and the two index statements on a server that
    has no contrib package, so the rest of the DDL can still be exercised; every
    case that turns the switch on asserts the two indexes are absent.  Without
    the switch the upgrade stops here, before the table is created, and leaves
    nothing behind.
    """

    installed = pg_trgm_installation()
    if installed is not None:
        schema = installed[0]
        if schema == PG_TRGM_SCHEMA:
            # Already where this migration wants it.  The comment decides the
            # ownership: with our marker an earlier run of this revision built
            # it (and its downgrade releases it), without it the operator
            # installed it and no downgrade may touch it.
            trgm_opclass()  # raises when the extension landed without its operator class
            return
        raise RuntimeError(
            PG_TRGM_ELSEWHERE
            % (schema, PG_TRGM_SCHEMA, PG_TRGM_SCHEMA, PG_TRGM_SCHEMA, PG_TRGM_SCHEMA)
        )

    if not extension_available("pg_trgm"):
        if trgm_index_disabled():
            # Test-only path (never set in CI or production): the server has no
            # contrib package, so neither the extension nor the two index
            # statements that need it are created -- and neither is the schema,
            # so nothing is left for a downgrade to clean up.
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
    # Only now does the schema belong to this migration: the marker is written
    # after both statements succeeded, in the same transaction, so a failed
    # upgrade rolls the comment back together with the extension.
    conn.exec_driver_sql(
        f"COMMENT ON SCHEMA {PG_TRGM_SCHEMA} IS '{TRGM_SCHEMA_OWNER}'"
    )
    trgm_opclass()  # raises when the extension landed without its operator class


def release_pg_trgm(conn) -> None:
    """Remove the extension and the schema *if this migration created them*.

    Called by the ``downgrade()`` of revision 0001 after the table and its
    indexes are gone -- the GIN index depends on the operator class, so the
    other order would be refused by PostgreSQL.  The ownership marker is the
    catalog comment of the schema, which survives process boundaries; an
    extension that carries no marker (installed by the operator, in ``trgm``
    or in another schema) is left exactly as found.

    Both drops are ``RESTRICT`` (the default): if something else started to
    depend on the extension, or the schema holds another object, PostgreSQL
    raises and the downgrade stops loudly instead of destroying the work of
    someone else.
    """

    comment = conn.exec_driver_sql(
        "SELECT obj_description(oid, 'pg_namespace') FROM pg_namespace"
        " WHERE nspname = %s",
        (PG_TRGM_SCHEMA,),
    ).scalar()
    if comment != TRGM_SCHEMA_OWNER:
        return  # not ours: never touch a pre-installed extension or schema
    conn.exec_driver_sql("DROP EXTENSION IF EXISTS pg_trgm")
    conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {PG_TRGM_SCHEMA}")


def trgm_opclass() -> str:
    """``gin_trgm_ops`` qualified by the schema the extension lives in."""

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
