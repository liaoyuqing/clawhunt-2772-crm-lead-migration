"""Read the constraint / index catalog of the test database."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine


def check_constraints(engine: Engine, table: str = "crm_lead") -> dict[str, str]:
    """name -> CHECK expression definition, for one table."""

    sql = text(
        "SELECT con.conname, pg_get_constraintdef(con.oid)"
        "  FROM pg_constraint con"
        "  JOIN pg_class rel ON rel.oid = con.conrelid"
        " WHERE rel.relname = :table AND con.contype = 'c'"
    )
    with engine.connect() as conn:
        return dict(conn.execute(sql, {"table": table}).all())


def foreign_keys(engine: Engine, table: str = "crm_interaction") -> dict[str, dict]:
    """FK name -> {definition, delete_rule} for one table."""

    sql = text(
        "SELECT con.conname, pg_get_constraintdef(con.oid), con.confdeltype"
        "  FROM pg_constraint con"
        "  JOIN pg_class rel ON rel.oid = con.conrelid"
        " WHERE rel.relname = :table AND con.contype = 'f'"
    )
    with engine.connect() as conn:
        return {
            row[0]: {"definition": row[1], "delete_rule": row[2]}
            for row in conn.execute(sql, {"table": table})
        }


def indexes(engine: Engine, table: str = "crm_lead") -> dict[str, dict]:
    """index name -> {definition, method} for one table."""

    sql = text(
        "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = :table"
    )
    with engine.connect() as conn:
        rows = conn.execute(sql, {"table": table}).all()
    out: dict[str, dict] = {}
    for name, definition in rows:
        method = "btree"
        marker = definition.find("USING ")
        if marker >= 0:
            method = definition[marker + 6:].split()[0]
        out[name] = {"definition": definition, "method": method}
    return out


def existing_columns(engine: Engine, table: str) -> set[str]:
    sql = text(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = 'public' AND table_name = :table"
    )
    with engine.connect() as conn:
        return {row[0] for row in conn.execute(sql, {"table": table})}


def _pgconstraint_exists(engine: Engine, table: str, name: str) -> bool:
    sql = text(
        "SELECT 1 FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid"
        " WHERE rel.relname = :table AND con.conname = :name"
    )
    with engine.connect() as conn:
        return conn.execute(sql, {"table": table, "name": name}).first() is not None


def table_exists(engine: Engine, table: str) -> bool:
    return bool(existing_columns(engine, table))


__all__ = [
    "check_constraints",
    "existing_columns",
    "foreign_keys",
    "indexes",
    "table_exists",
]
