"""A migration-free PostgreSQL 16 schema and Alembic state for one test.

Used by the negative controls: to prove that an *equivalent* run on a
database that never received migrations does *not* report a clean
``alembic check``, i.e. that the green check of the project is not vacuous.

* ``build_baseline_model_objects(conn)`` creates every object that
  ``Base.metadata`` knows about (``metadata.create_all``), which is the
  state a fresh developer database is in when nobody migrates it.
* ``write_equivalent_revision(cfg)`` writes one Alembic revision whose
  ``upgrade()`` is ``metadata.create_all`` and an equivalent ``downgrade()``
  drops it again, stamped as the current head.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Connection

from crm.shared.base import Base

REVISION_TEMPLATE = '''"""Generated baseline revision used by the negative-control test.""""

from alembic import op

from crm.shared.base import Base

revision = "negctl_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
'''


def build_baseline_model_objects(connection: Connection) -> None:
    """Create the model tables only, without foreign keys or indexes.

    ``CREATE INDEX CONCURRENTLY`` is not available inside a transaction and the
    trigram operator class needs an extension this template database may not
    have, so indexes are simply not created: the point of this helper is a
    table layout that does not match the migration history.
    """

    bind = connection.execution_options()
    for table in Base.metadata.sorted_tables:
        create = sa.schema.CreateTable(table, include_foreign_key_constraints=[])
        bind.execute(create)


def write_equivalent_revision(cfg: Config) -> Path:
    versions = Path(cfg.get_main_option("script_location")) / "versions"
    path = versions / "negctl_baseline.py"
    path.write_text(REVISION_TEMPLATE, encoding="utf-8")
    return path


def stamp_equivalent(cfg: Config) -> None:
    command.stamp(cfg, "negctl_baseline")


def drop_model_objects(connection: Connection) -> None:
    Base.metadata.drop_all(bind=connection)


__all__ = [
    "build_baseline_model_objects",
    "drop_model_objects",
    "stamp_equivalent",
    "write_equivalent_revision",
]