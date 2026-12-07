"""crm_interaction.lead_id -> crm_lead.id once crm_interaction exists (S2-CRM-005)

Revision ID: 0002_interaction_lead_fk
Revises: 0001_lead_table
Create Date: 2026-12-07

``crm_interaction`` belongs to a later CRM ticket.  Revision 0001 adds the
``lead_id`` foreign key only when the table already exists; this revision
finishes the job on a database where the table is created afterwards (the CRM
interaction ticket builds on this head).  When the table exists and the
constraint is already present the step is a no-op, so running
``alembic upgrade head`` twice on any database is safe and ``alembic check``
stays clean.

``downgrade()`` drops the constraint and the column comment it manages, so a
downgrade of this head followed by ``alembic check`` reports no drift.

The constraint is dropped with ``DROP CONSTRAINT IF EXISTS`` and created only
after a ``pg_constraint`` lookup, so both directions can run against a table
whose shape another ticket is still free to change.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from crm.migrations.helpers import (
    INTERACTION_LEAD_FK,
    LEAD_ID_COMMENT,
    capture_interaction_comments,
    restore_interaction_comments,
)

revision: str = "0002_interaction_lead_fk"
down_revision: str | None = "0001_lead_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _table_exists(conn) -> bool:
    return bool(
        conn.exec_driver_sql("SELECT to_regclass('crm_interaction') IS NOT NULL").scalar()
    )


def _constraint_exists(conn) -> bool:
    return bool(
        conn.exec_driver_sql(
            "SELECT 1 FROM pg_constraint"
            " WHERE conname = %s AND conrelid = 'crm_interaction'::regclass",
            (INTERACTION_LEAD_FK,),
        ).first()
    )


def upgrade() -> None:
    conn = op.get_bind()
    if not _table_exists(conn):
        return
    if not _constraint_exists(conn):
        conn.exec_driver_sql(
            f"ALTER TABLE crm_interaction ADD CONSTRAINT {INTERACTION_LEAD_FK} "
            "FOREIGN KEY (lead_id) REFERENCES crm_lead (id) ON DELETE SET NULL"
        )
    conn.exec_driver_sql(
        f"COMMENT ON COLUMN crm_interaction.lead_id IS '{LEAD_ID_COMMENT}'"
    )


def downgrade() -> None:
    conn = op.get_bind()
    if not _table_exists(conn):
        return
    captured = capture_interaction_comments()
    conn.exec_driver_sql(
        f"ALTER TABLE crm_interaction DROP CONSTRAINT IF EXISTS {INTERACTION_LEAD_FK}"
    )
    restore_interaction_comments(captured)
