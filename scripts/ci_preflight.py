"""CI preflight for the crm_lead migration.

The migration creates a GIN trigram index, so the PostgreSQL 16 service
container must be able to install the pg_trgm extension.  The official
postgres:16 image already ships contrib, so this script verifies the
extension is available instead of installing a package by name.

It also creates the template database used by TEST_DATABASE_URL.
"""

import os

import psycopg


def main() -> int:
    url = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(url, autocommit=True) as conn:
        row = conn.execute(
            "select default_version from pg_available_extensions where name = %s",
            ("pg_trgm",),
        ).fetchone()
        if row is None:
            raise SystemExit(
                "pg_trgm is not available on this PostgreSQL server: the "
                "company-name GIN trigram index is part of this migration and "
                "is never replaced by a weaker index."
            )
        print("pg_trgm available, default_version=" + row[0])
        conn.execute("drop database if exists crm_ci_template")
        conn.execute("create database crm_ci_template")
        print("template database crm_ci_template created")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())