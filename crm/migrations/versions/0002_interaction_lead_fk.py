"""crm_interaction.lead_id -> crm_lead.id, with the table in place (S2-CRM-005)

Revision ID: 0002_interaction_lead_fk
Revises: 0001_lead_table
Create Date: 2026-12-07

The interaction ticket declares no dependencies ("use an interface stub or
mock if needed"), yet AC1 and AC4 have to observe the foreign key after
``upgrade head`` on a database where that ticket has not landed.  This
revision therefore finishes the schema itself: when ``crm_interaction`` is
absent it creates the minimal stand-in shape from
``helpers.INTERACTION_STUB_DDL`` and marks the table with
``helpers.INTERACTION_STUB_COMMENT``, then attaches the foreign key.  A table
that is already there -- created by the interaction ticket, or by an earlier
upgrade -- is used as-is and never reshaped.

``upgrade head`` is idempotent (constraint looked up in ``pg_constraint``
first, table creation guarded by ``to_regclass``) and ``alembic check`` stays
clean afterwards.

``downgrade()`` drops the constraint and the column comment this revision
wrote.  It drops the table only when the ownership comment proves this
revision created it, so an interaction table owned by the other ticket
survives the downgrade with its own comment untouched.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from crm.migrations.helpers import (
    INTERACTION_LEAD_FK,
    LEAD_ID_COMMENT,
    capture_interaction_comments,
    drop_interaction_stub,
    ensure_interaction_table,
    interaction_stub_owned_by_migration,
    restore_interaction_comments,
)

revision: str = "0002_interaction_lead_fk"
down_revision: str | None = "0001_lead_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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
    ensure_interaction_table(conn)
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
    ours = interaction_stub_owned_by_migration(conn)
    captured = (None, None) if ours else capture_interaction_comments()
    if ours:
        drop_interaction_stub(conn)
        return
    conn.exec_driver_sql(
        f"ALTER TABLE crm_interaction DROP CONSTRAINT IF EXISTS {INTERACTION_LEAD_FK}"
    )
    restore_interaction_comments(captured)
