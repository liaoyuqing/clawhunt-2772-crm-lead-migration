"""crm_lead: lead table + crm_interaction.lead_id foreign key (S2-CRM-005)

Revision ID: 0001_lead_table
Revises:
Create Date: 2026-12-07

Creates the CRM lead table with the platform-wide columns (UUID id, org_id,
site_id, created_at, created_by, updated_at, deleted_at), the lead business
columns, ten CHECK constraints, the three composite indexes and the
``company_name`` text index, and adds the ``lead_id`` foreign key to
``crm_interaction`` (``ON DELETE SET NULL``).

``downgrade()`` removes everything in reverse order, restores the table and
column comments of ``crm_interaction`` exactly as they were found, and leaves
no revision-level residue.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from crm.migrations.helpers import (
    LEAD_ID_COMMENT,
    capture_interaction_comments,
    release_pg_trgm,
    require_pg_trgm,
    restore_interaction_comments,
    trgm_index_disabled,
    trgm_opclass,
)

revision: str = "0001_lead_table"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INTERACTION_FK = "fk_crm_interaction_lead_id_crm_lead"
#: Database comments found on crm_interaction before this revision ran.
_CAPTURED_COMMENTS: tuple[str | None, str | None] | None = None


def _interaction_table_exists(conn) -> bool:
    return conn.exec_driver_sql("SELECT to_regclass('crm_interaction') IS NOT NULL").scalar()


def _interaction_fk_exists(conn) -> bool:
    return bool(
        conn.exec_driver_sql(
            "SELECT 1 FROM pg_constraint WHERE conname = %s AND conrelid = 'crm_interaction'::regclass",
            (INTERACTION_FK,),
        ).first()
    )


def upgrade() -> None:
    op.create_table(
        "crm_lead",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("source_detail", sa.String(length=200), nullable=True),
        sa.Column("company_name", sa.String(length=200), nullable=False),
        sa.Column("contact_name", sa.String(length=50), nullable=True),
        sa.Column("mobile", sa.String(length=16), nullable=True),
        sa.Column("demand_summary", sa.Text(), nullable=True),
        sa.Column("initial_score", sa.SmallInteger(), nullable=True),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'new'"),
            nullable=False,
        ),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_contacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("follow_up_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disqualify_reason", sa.String(length=20), nullable=True),
        sa.Column("company_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("contact_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("converted_opportunity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("merged_into_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "source IN ('website_form', 'mini_program', 'event', 'referral', "
            "'walk_in', 'partner', 'outbound', 'other')",
            name=op.f("ck_crm_lead_source_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('new', 'assigned', 'contacting', 'qualified', "
            "'converted', 'disqualified', 'recycled')",
            name=op.f("ck_crm_lead_status_valid"),
        ),
        sa.CheckConstraint(
            "(disqualify_reason IS NULL) OR disqualify_reason IN "
            "('no_demand', 'unreachable', 'duplicate', 'competitor', 'other')",
            name=op.f("ck_crm_lead_disqualify_reason_valid"),
        ),
        sa.CheckConstraint(
            "(disqualify_reason IS NULL) OR status IN ('disqualified', 'recycled')",
            name=op.f("ck_crm_lead_disqualify_reason_status"),
        ),
        sa.CheckConstraint(
            "initial_score IS NULL OR initial_score BETWEEN 0 AND 100",
            name=op.f("ck_crm_lead_initial_score_range"),
        ),
        sa.CheckConstraint(
            "NOT ((status IN ('assigned', 'contacting', 'qualified', 'converted')) "
            "AND (owner_user_id IS NULL)) IS TRUE",
            name=op.f("ck_crm_lead_owner_required"),
        ),
        sa.CheckConstraint(
            "status <> 'assigned' OR assigned_at IS NOT NULL",
            name=op.f("ck_crm_lead_assigned_at_required"),
        ),
        sa.CheckConstraint(
            "status <> 'contacting' OR first_contacted_at IS NOT NULL",
            name=op.f("ck_crm_lead_contacted_at_required"),
        ),
        sa.CheckConstraint(
            "merged_into_id IS NULL OR merged_into_id <> id",
            name=op.f("ck_crm_lead_merged_into_not_self"),
        ),
        # E.164: + then 7 to 15 digits; the stored value keeps the + sign and has
        # no separators (Lead.normalize_mobile produces this form).
        sa.CheckConstraint(
            r"mobile IS NULL OR mobile ~ '^\+[1-9][0-9]{6,14}$'",
            name=op.f("ck_crm_lead_mobile_e164"),
        ),
        # self-detection: the merge source is always a different lead row.
        sa.ForeignKeyConstraint(
            ["merged_into_id"],
            ["crm_lead.id"],
            name=op.f("fk_crm_lead_merged_into_id_crm_lead"),
            ondelete="SET NULL",
        ),
        # primary key: UUID generated by the database, never by the caller.
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crm_lead")),
    )

    # Index 1: due / overdue leads of one tenant by status (live rows only).
    op.create_index(
        "ix_crm_lead_org_status_due",
        "crm_lead",
        ["org_id", "status", "follow_up_due_at"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    # Index 2: workload of one owner inside one tenant.
    op.create_index(
        "ix_crm_lead_org_owner_status",
        "crm_lead",
        ["org_id", "owner_user_id", "status"],
    )
    # Index 3: phone lookup for in-tenant de-duplication (live phone rows).
    op.create_index(
        "ix_crm_lead_org_mobile",
        "crm_lead",
        ["org_id", "mobile"],
        postgresql_where=sa.text("mobile IS NOT NULL"),
    )
    # Index 4: company-name lookup.  The trigram index needs the pg_trgm
    # extension, and this migration therefore asks for it explicitly: on a
    # stock PostgreSQL build it is installed, on a build that does not ship
    # it the migration raises instead of silently serving LIKE '%x%' scans.
    # text_pattern_ops indexes an equality lookup and every anchor-prefix
    # search on any server, so the operator class is always usable.
    # The test switch pins the two statements below off on a server without
    # contrib; the requirement itself stays in force (see require_pg_trgm)
    # and the call happens before the table is created, so a failed upgrade
    # leaves nothing behind.
    require_pg_trgm()
    if not trgm_index_disabled():
        op.create_index(
            "ix_crm_lead_company_name_trgm",
            "crm_lead",
            ["company_name"],
            postgresql_using="gin",
            postgresql_ops={"company_name": trgm_opclass()},
        )
        op.create_index(
            "ix_crm_lead_company_name_prefix",
            "crm_lead",
            ["company_name"],
            postgresql_ops={"company_name": "text_pattern_ops"},
        )

    # crm_interaction.lead_id -> crm_lead.id (ON DELETE SET NULL): contact
    # history survives the removal of its lead.  crm_interaction itself is
    # delivered by a later CRM ticket: when the table does not exist yet this
    # step is skipped, and revision 0002 attaches the constraint as soon as
    # the table appears.
    conn = op.get_bind()
    global _CAPTURED_COMMENTS
    if _interaction_table_exists(conn):
        _CAPTURED_COMMENTS = capture_interaction_comments()
        if not _interaction_fk_exists(conn):
            conn.exec_driver_sql(
                f"ALTER TABLE crm_interaction ADD CONSTRAINT {INTERACTION_FK} "
                "FOREIGN KEY (lead_id) REFERENCES crm_lead (id) ON DELETE SET NULL"
            )
        conn.exec_driver_sql(
            f"COMMENT ON COLUMN crm_interaction.lead_id IS '{LEAD_ID_COMMENT}'"
        )


def downgrade() -> None:
    conn = op.get_bind()
    if _interaction_table_exists(conn):
        conn.exec_driver_sql(
            f"ALTER TABLE crm_interaction DROP CONSTRAINT IF EXISTS {INTERACTION_FK}"
        )
        restore_interaction_comments(
            _CAPTURED_COMMENTS if _CAPTURED_COMMENTS is not None else (None, None)
        )
    # Both indexes are absent when the test switch pinned them off; IF EXISTS
    # keeps the downgrade identical on both kinds of server.
    op.drop_index(
        "ix_crm_lead_company_name_prefix",
        table_name="crm_lead",
        if_exists=True,
    )
    op.drop_index(
        "ix_crm_lead_company_name_trgm",
        table_name="crm_lead",
        if_exists=True,
    )
    op.drop_index("ix_crm_lead_org_mobile", table_name="crm_lead")
    op.drop_index("ix_crm_lead_org_owner_status", table_name="crm_lead")
    op.drop_index("ix_crm_lead_org_status_due", table_name="crm_lead")
    op.drop_table("crm_lead")
    # Last, and only now: the GIN index above depended on the operator class of
    # pg_trgm, so the extension is dropped after the table.  release_pg_trgm
    # removes the trgm schema and the extension only when upgrade() created
    # them (the schema carries its ownership marker); an extension that was
    # installed before this migration, in trgm or elsewhere, stays untouched.
    release_pg_trgm(conn)
