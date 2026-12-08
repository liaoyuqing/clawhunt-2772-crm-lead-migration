"""Small helpers shared by every revision file."""

from __future__ import annotations

import os

from alembic import op

#: Schema the pg_trgm extension is installed into (never ``public``).
PG_TRGM_SCHEMA = "trgm"

#: Name of the extension itself (the catalogue calls it extname).
PG_TRGM_EXTENSION = "pg_trgm"

#: The table this migration owns; its own indexes are not "foreign" users.
LEAD_TABLE = "crm_lead"

#: Raised (and printed by `alembic upgrade`) when the server cannot supply
#: the extension.  "%" is escaped because psycopg formats the message.
PG_TRGM_MISSING = (
    "pg_trgm extension is not available on this PostgreSQL server. The "
    "company-name GIN trigram index is part of this migration, so the "
    "upgrade stops here instead of silently creating a weaker index. Get "
    "pg_trgm onto the server: the official PostgreSQL 16 image already "
    "ships it (check with: SELECT default_version FROM "
    "pg_available_extensions WHERE name = 'pg_trgm'), and on Debian or PGDG "
    "the extension files are part of the postgresql-16 package itself "
    "(dpkg -S .../extension/pg_trgm.control answers with postgresql-16), so "
    "installing postgresql-16 is enough; on Ubuntu the meta package "
    "postgresql-contrib pulls the matching server package in. Then run the "
    "upgrade again."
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

#: Raised when objects outside this migration still use the pg_trgm extension.
PG_TRGM_IN_USE = (
    "pg_trgm cannot be released because %d object(s) outside this migration "
    "still depend on it: %s. The downgrade stops instead of dropping the "
    "extension under them; drop or repoint those objects first, then run the "
    "downgrade again."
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


def trgm_external_dependents(conn) -> list[str]:
    """Objects outside this migration that still depend on pg_trgm.

    The extension installs an operator class, operators and functions; those
    are *members* of the extension and disappear together with it.  What has to
    be checked before a DROP are the objects built on top of them that are
    **not** owned by the extension: an index on another table that uses
    trgm.gin_trgm_ops, a function that calls similarity(), a view on such a
    table.

    pg_depend is asked twice.  The first pass collects the members of the
    extension (deptype = e); the second pass collects everything that depends
    on one of those members with a *normal* dependency (deptype = n) and is
    not itself a member.  The support functions of an operator class
    (pg_amproc) and the operator / operator-family wiring (pg_amop,
    pg_opfamily) are the extension's own bookkeeping and are left out:
    PostgreSQL reports them as members of the extension, not as users of it.

    Returns a list of human readable names; empty when nothing outside this
    migration uses the extension.
    """

    row = conn.exec_driver_sql(
        "SELECT oid FROM pg_extension WHERE extname = %s", (PG_TRGM_EXTENSION,)
    ).first()
    if row is None:
        return []
    extension_oid = row[0]
    return [
        f"{kind} {name}"
        for name, kind in conn.exec_driver_sql(
            "SELECT pg_describe_object(d.classid, d.objid, d.objsubid), "
            "       d.classid::regclass::text "
            "  FROM pg_depend d "
            "  JOIN (SELECT classid, objid FROM pg_depend "
            "         WHERE refclassid = 'pg_extension'::regclass "
            "           AND refobjid = %s AND deptype = 'e') m "
            "    ON m.classid = d.refclassid AND m.objid = d.refobjid "
            " WHERE d.deptype = 'n' "
            "   AND d.classid NOT IN ('pg_amproc'::regclass, "
            "                         'pg_amop'::regclass, "
            "                         'pg_opfamily'::regclass) "
            "   AND NOT (d.classid = 'pg_class'::regclass "
            "         AND EXISTS (SELECT 1 FROM pg_index i "
            "                       WHERE i.indexrelid = d.objid "
            "                         AND i.indrelid = to_regclass(%s))) "
            "   AND NOT EXISTS (SELECT 1 FROM pg_depend own "
            "                    WHERE own.classid = d.classid "
            "                      AND own.objid = d.objid "
            "                      AND own.refclassid = 'pg_extension'::regclass "
            "                      AND own.refobjid = %s "
            "                      AND own.deptype = 'e') "
            " ORDER BY 1",
            (extension_oid, LEAD_TABLE, extension_oid),
        ).all()
    ]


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

    # Occupancy check before the destructive step: if somebody built an index,
    # a function or a view on top of the extension, the downgrade stops with a
    # readable error instead of dropping the extension under their feet.  The
    # table and its own indexes are already gone at this point, so anything
    # still listed here belongs to somebody else.
    blockers = trgm_external_dependents(conn)
    if blockers:
        raise RuntimeError(
            PG_TRGM_IN_USE % (len(blockers), ", ".join(blockers))
        )

    conn.exec_driver_sql(f"DROP EXTENSION IF EXISTS {PG_TRGM_EXTENSION}")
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


#: Comment that marks the stand-in crm_interaction table as this migration's
#: own.  It is the only proof the table was created here, so a downgrade never
#: drops a table the interaction ticket created.
INTERACTION_STUB_COMMENT = "clawhunt-2772:s2-crm-005:interaction-stub"

#: Minimal shape of crm_interaction used when the owning ticket has not landed
#: yet.  That ticket declares no dependencies ("use an interface stub or mock
#: if needed"), and AC1/AC4 have to observe the foreign key on any fresh
#: database, so the revision creates exactly the columns the FK needs plus the
#: ones the ticket's own cases touch.  The interaction ticket owns every other
#: column and can extend the table later without touching this revision.
INTERACTION_STUB_DDL = (
    "CREATE TABLE crm_interaction ("
    " id uuid PRIMARY KEY DEFAULT gen_random_uuid(),"
    " org_id uuid NOT NULL,"
    " site_id uuid,"
    " created_at timestamptz NOT NULL DEFAULT now(),"
    " created_by uuid,"
    " updated_at timestamptz NOT NULL DEFAULT now(),"
    " deleted_at timestamptz,"
    " lead_id uuid,"
    " channel varchar(20) NOT NULL,"
    " occurred_at timestamptz NOT NULL DEFAULT now(),"
    " summary text)"
)


def interaction_table_exists(conn=None) -> bool:
    """True when crm_interaction is on the search path."""

    conn = conn if conn is not None else op.get_bind()
    return bool(
        conn.exec_driver_sql(
            "SELECT to_regclass('crm_interaction') IS NOT NULL"
        ).scalar()
    )


def interaction_stub_owned_by_migration(conn=None) -> bool:
    """True when the table comment proves this migration created the table."""

    conn = conn if conn is not None else op.get_bind()
    if not interaction_table_exists(conn):
        return False
    row = conn.exec_driver_sql(
        "SELECT obj_description('crm_interaction'::regclass, 'pg_class')"
    ).first()
    return bool(row) and row[0] == INTERACTION_STUB_COMMENT


def ensure_interaction_table(conn=None) -> bool:
    """Create the stand-in table when it is absent; True when created.

    A table that is already there -- whichever ticket created it -- is left
    untouched, so this is safe on a database where the interaction ticket
    landed before the upgrade.
    """

    conn = conn if conn is not None else op.get_bind()
    if interaction_table_exists(conn):
        return False
    conn.exec_driver_sql(INTERACTION_STUB_DDL)
    conn.exec_driver_sql(
        "COMMENT ON TABLE crm_interaction IS '" + INTERACTION_STUB_COMMENT + "'"
    )
    return True


def drop_interaction_stub(conn=None) -> bool:
    """Drop the stand-in table, but only when this migration created it."""

    conn = conn if conn is not None else op.get_bind()
    if not interaction_stub_owned_by_migration(conn):
        return False
    conn.exec_driver_sql("DROP TABLE crm_interaction")
    return True
