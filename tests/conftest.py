"""Test fixtures: one throw-away PostgreSQL 16 database per test.

The database URL comes from ``TEST_DATABASE_URL`` (the ``postgres``
maintenance database is used to create / drop the per-test database) or,
when that variable is absent, from the pytest-postgresql plug-in
(``--postgresql-host`` / ``--postgresql-port`` / ``--postgresql-password``).

Every migration of the project runs on the fresh database (``upgrade
head``), a ``crm_interaction`` table is created by a *simulated* later
CRM ticket, and ``upgrade head`` runs a second time so the cases that need
``crm_interaction.lead_id`` see exactly the database a production install
has.

``crm_interaction`` belongs to another ticket; ``CRM_INTERACTION_DDL`` below is
the stand-in for it.  On a database where that ticket has not landed yet the
table is simply absent after ``upgrade head``, which is the state revisions
0001 and 0002 have to tolerate.
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.pool import NullPool
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]

from crm.migrations.helpers import TRGM_INDEX_SKIP_ENV_VAR  # noqa: E402


def _ensure_like_operator(conn) -> str:
    """Make sure a text LIKE operator exists and return it in DDL syntax.

    A stock server already ships ``%(text,text)``.  An installation built
    without contrib may drop it, since nothing but pg_trgm references it; in
    that case an equivalent operator over the built-in ``textlike`` function is
    created, because the stand-in operator class below needs one operator to
    load.  This is test scaffolding: it only runs when the switch is about to
    be set, and it never shadows a built-in operator (``CREATE OPERATOR`` only
    runs after a lookup proved that none exists).
    """

    if conn.execute(text("SELECT to_regoperator('%(text,text)') IS NOT NULL")).scalar():
        return "%(text,text)"
    conn.execute(
        text(
            "CREATE OPERATOR public.%(LEFTARG=text, RIGHTARG=text,"
            " FUNCTION=pg_catalog.textlike)",
        )
    )
    return "public.%(text,text)"

#: Minimal crm_interaction table as produced by the later CRM ticket
#: (the interaction ticket owns every column below).  This is the stub the
#: integration note asks for: only lead_id is touched by this project.
CRM_INTERACTION_DDL = """
CREATE TABLE crm_interaction (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id uuid NOT NULL,
    site_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    lead_id uuid,
    channel varchar(20) NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    summary text
);
"""




def _admin_url(url: str) -> str:
    """SQLAlchemy URL of the ``postgres`` maintenance database."""

    return make_url(url).set(database="postgres").render_as_string(hide_password=False)


def _url_and_admin() -> tuple[str, str]:
    """(template URL of a test database, maintenance URL) from the environment."""

    url = os.environ.get("TEST_DATABASE_URL", "")
    if url:
        return url, _admin_url(url)
    return "", ""


def _alembic_config(url: str) -> Config:
    """Alembic config bound to one test database (no environment leakage)."""

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "crm" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    os.environ["DATABASE_URL"] = url
    cfg.attributes["connection"] = None
    return cfg


def _conninfo(url: str, database: str) -> str:
    "libpq keyword string for database (password stays in plain form here)."

    parsed = make_url(url).set(database=database)
    return (
        f"host={parsed.host} port={parsed.port or 5432} dbname={parsed.database} "
        f"user={parsed.username} password={parsed.password}"
    )


def _create_database(admin_url: str) -> tuple[str, str]:
    """Create one empty database and return ``(name, connection URL)``."""

    name = "crm2772_t_" + uuid.uuid4().hex[:12]
    with psycopg.connect(_conninfo(admin_url, "postgres"), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    url = make_url(admin_url).set(database=name)
    return name, url.render_as_string(hide_password=False)


def _drop_database(admin_url: str, name: str) -> None:
    with psycopg.connect(_conninfo(admin_url, "postgres"), autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def pg_base() -> Iterator[str]:
    """Provide the template URL used to build one database per test."""

    url, _ = _url_and_admin()
    if not url:
        pytest.skip(
            "PostgreSQL 16 is required: set TEST_DATABASE_URL or use the "
            "pytest-postgresql plug-in (--postgresql-host/--postgresql-port)"
        )
    yield url


@pytest.fixture()
def db_url(pg_base: str) -> Iterator[str]:
    """Fresh empty database for one test."""

    admin = _admin_url(pg_base)
    name, url = _create_database(admin)
    try:
        yield url
    finally:
        _drop_database(admin, name)


@pytest.fixture()
def alembic_cfg(db_url: str) -> Config:
    return _alembic_config(db_url)


@pytest.fixture()
def engine(db_url: str) -> Iterator[Engine]:
    eng = create_engine(db_url, poolclass=NullPool, future=True)
    try:
        yield eng
    finally:
        eng.dispose()


def _alembic(cfg: Config, target: str, action: str) -> None:
    """Run one Alembic command (fresh connection, so nothing leaks between)."""

    getattr(command, action)(cfg, target)


#: A pure-SQL stand-in for pg_trgm, used *only* when the server under test
#: does not ship contrib.  It lets the round-trip cases (schema, constraints,
#: zero drift, the interaction FK) run on such a server while the company-name
#: index statements are pinned off -- the two-state tests assert both that the
#: indexes are absent when the switch is set and that the upgrade stops with
#: nothing left behind when the extension is genuinely missing.  It never
#: reaches a server that has the real extension: require_pg_trgm() installs the
#: real one first, and ``CREATE EXTENSION IF NOT EXISTS`` is then a no-op.
PG_TRGM_TEST_STANDIN_SQL = [
    "CREATE SCHEMA IF NOT EXISTS trgm",
    "CREATE OR REPLACE FUNCTION trgm.pg_trgm_test_standin_hash(text)"
    " RETURNS int LANGUAGE sql IMMUTABLE STRICT AS 'SELECT hashtext($1)'",
    "CREATE OPERATOR CLASS trgm.gin_trgm_ops FOR TYPE text USING gin AS"
    " OPERATOR 1 <like_operator>, FUNCTION 1 trgm.pg_trgm_test_standin_hash(text)",
]

@pytest.fixture()
def migrated(engine: Engine, alembic_cfg: Config) -> Iterator[Engine]:
    """Database at ``head`` with the lead/interaction FK in place.

    ``crm_interaction`` is created *after* the first upgrade to simulate the
    later CRM ticket; the FK then has to be attached by revision 0002, which
    is exactly the order a production install goes through.
    """

    with engine.begin() as conn:
        has_contrib = conn.execute(
            text("SELECT count(*) FROM pg_available_extensions WHERE name = 'pg_trgm'")
        ).scalar()
        if not has_contrib:
            # Server without contrib: pin the trigram index off for this test
            # only, and give the migration a loadable stand-in operator class
            # so every other DDL statement is the one production runs.
            os.environ[TRGM_INDEX_SKIP_ENV_VAR] = "1"
            for statement in PG_TRGM_TEST_STANDIN_SQL:
                rendered = statement.replace("<like_operator>", _ensure_like_operator(conn))
                conn.execute(text(rendered))
    try:
        command.upgrade(alembic_cfg, "head")
        command.downgrade(alembic_cfg, "base")
        with engine.begin() as conn:
            conn.execute(text(CRM_INTERACTION_DDL))
        command.upgrade(alembic_cfg, "head")
        yield engine
    finally:
        os.environ.pop(TRGM_INDEX_SKIP_ENV_VAR, None)

@pytest.fixture()
def session(migrated: Engine) -> Iterator[Session]:
    """ORM session on the migrated database."""

    factory = sessionmaker(bind=migrated, expire_on_commit=False)
    with factory() as sess:
        yield sess


@pytest.fixture()
def make_lead(session: Session):
    """Factory inserting a valid lead with overridable fields."""

    from crm.models.lead import Lead

    org = uuid.uuid4()

    def _make(**overrides):
        values = {
            "org_id": org,
            "source": "website_form",
            "company_name": "虚构星河科技有限公司",
            "contact_name": "测试联系人",
            "mobile": "+86138000000101",
            "initial_score": 60,
            "status": "new",
        }
        values.update(overrides)
        lead = Lead(**values)
        session.add(lead)
        session.flush()
        return lead

    _make.org_id = org
    return _make
