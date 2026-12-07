"""``crm_lead`` - inbound sales lead of the member-space platform.

Ticket S2-CRM-005 (Stage ii, CRM core objects).  A lead is captured from one
of the eight acquisition channels, scored by hand (``initial_score``, 0-100),
and then moves through a small state machine until it becomes a business
opportunity or is recycled back to the public pool::

    new -> assigned -> contacting -> qualified -> converted
                                \-> disqualified -> recycled -> new (re-assign)

Invariants enforced by the database (not only by the ORM):

* ``initial_score`` is either NULL or between 0 and 100;
* a lead in status assigned / contacting / qualified / converted always has
  an ``owner_user_id`` (any other status may or may not have one);
* ``disqualify_reason`` is allowed only on ``disqualified`` / ``recycled`` rows;
* ``merged_into_id`` points to another lead (deduplication) and never to the
  row itself;
* ``org_id`` / ``site_id`` / ``owner_user_id`` / ``company_id`` /
  ``contact_id`` / ``converted_opportunity_id`` are plain UUID columns without
  foreign keys for now - the organisation, site, user, company, contact and
  opportunity tables are delivered by other tickets of the same phase and are
  referenced by id only.
"""

from __future__ import annotations

import datetime as dt
import enum
import uuid

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    and_,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, Session, mapped_column

from crm.shared.base import Base, OrgScopedMixin, TimestampMixin, UUIDPrimaryKeyMixin


class LeadSource(str, enum.Enum):
    """Acquisition channel of a lead (column ``source``)."""

    WEBSITE_FORM = "website_form"  # 官网表单
    MINI_PROGRAM = "mini_program"  # 小程序
    EVENT = "event"  # 活动报名
    REFERRAL = "referral"  # 会员推荐
    WALK_IN = "walk_in"  # 到访
    PARTNER = "partner"  # 渠道伙伴
    OUTBOUND = "outbound"  # 主动开发
    OTHER = "other"  # 其他


class LeadStatus(str, enum.Enum):
    """Lifecycle status of a lead (column ``status``)."""

    NEW = "new"  # 待分配 / 公海
    ASSIGNED = "assigned"  # 已分配
    CONTACTING = "contacting"  # 跟进中
    QUALIFIED = "qualified"  # 有效
    CONVERTED = "converted"  # 已转商机
    DISQUALIFIED = "disqualified"  # 无效
    RECYCLED = "recycled"  # 退回公海


class LeadDisqualifyReason(str, enum.Enum):
    """Why a lead was marked invalid (column ``disqualify_reason``)."""

    NO_DEMAND = "no_demand"  # 无需求
    UNREACHABLE = "unreachable"  # 联系不上
    DUPLICATE = "duplicate"  # 重复
    COMPETITOR = "competitor"  # 竞品
    OTHER = "other"  # 其他


#: Statuses that must carry an owner (CHECK ck_crm_lead_owner_required).
OWNER_REQUIRED_STATUSES: tuple[str, ...] = (
    LeadStatus.ASSIGNED.value,
    LeadStatus.CONTACTING.value,
    LeadStatus.QUALIFIED.value,
    LeadStatus.CONVERTED.value,
)

#: Statuses allowed to carry a disqualify reason.
DISQUALIFIED_STATUSES: tuple[str, ...] = (
    LeadStatus.DISQUALIFIED.value,
    LeadStatus.RECYCLED.value,
)

SOURCES: tuple[str, ...] = tuple(s.value for s in LeadSource)
STATUSES: tuple[str, ...] = tuple(s.value for s in LeadStatus)
DISQUALIFY_REASONS: tuple[str, ...] = tuple(r.value for r in LeadDisqualifyReason)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    """Render ``column IN ('a','b',...)`` as literal SQL for CHECK constraints."""

    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def owner_required_violations(
    status_column: str = "status", owner_column: str = "owner_user_id"
) -> str:
    """SQL predicate that is TRUE only for rows breaking the owner rule.

    Used twice on purpose: inside the CHECK constraint of the table and inside
    the application-level guard (:meth:`Lead.owner_required_violations`), so a
    guard can never pass a row that the database would accept.

    ``NOT (...) IS TRUE`` is FALSE for every legal row, including rows where
    the raw comparison would be unknown (a NULL CHECK result counts as passed).
    """

    return (
        f"NOT (({_in_list(status_column, OWNER_REQUIRED_STATUSES)})"
        f" AND ({owner_column} IS NULL)) IS TRUE"
    )

class Lead(UUIDPrimaryKeyMixin, OrgScopedMixin, TimestampMixin, Base):
    """One inbound lead (table ``crm_lead``)."""

    __tablename__ = "crm_lead"

    # -- business columns -------------------------------------------------
    # source / source_detail: which channel brought the lead in, plus free text
    # (a campaign name, the referrer member, the partner id ...).
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    source_detail: Mapped[str | None] = mapped_column(String(200), nullable=True)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact_name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # mobile: stored in E.164 form (+<digits>, at most 15 digits).
    mobile: Mapped[str | None] = mapped_column(String(16), nullable=True)
    demand_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # initial_score: manual first-pass score, 0-100 (0 = worst, 100 = best);
    # smallint keeps the storage to 2 bytes, NULL means "not scored yet".
    initial_score: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    # owner_user_id: the sales rep who owns the lead.  No FK yet: the user
    # table is delivered by another ticket of the same phase.
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'new'")
    )
    # assigned_at: set when the lead leaves the public pool;
    # first_contacted_at: set on the first logged touch point;
    # follow_up_due_at: SLA clock of the current follow-up.
    assigned_at: Mapped[dt.datetime | None] = mapped_column(nullable=True)
    first_contacted_at: Mapped[dt.datetime | None] = mapped_column(nullable=True)
    follow_up_due_at: Mapped[dt.datetime | None] = mapped_column(nullable=True)
    disqualify_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Columns of cross-ticket objects (no foreign keys until those tables land).
    company_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    converted_opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    # merged_into_id: this lead was merged into another one (duplicate).
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "crm_lead.id",
            name="fk_crm_lead_merged_into_id_crm_lead",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(_in_list("source", SOURCES), name="source_valid"),
        CheckConstraint(_in_list("status", STATUSES), name="status_valid"),
        CheckConstraint(
            "(disqualify_reason IS NULL) OR "
            + _in_list("disqualify_reason", DISQUALIFY_REASONS),
            name="disqualify_reason_valid",
        ),
        CheckConstraint(
            "(disqualify_reason IS NULL) OR " + _in_list("status", DISQUALIFIED_STATUSES),
            name="disqualify_reason_status",
        ),
        CheckConstraint(
            "initial_score IS NULL OR initial_score BETWEEN 0 AND 100",
            name="initial_score_range",
        ),
        CheckConstraint(owner_required_violations(), name="owner_required"),
        CheckConstraint(
            "status <> 'assigned' OR assigned_at IS NOT NULL",
            name="assigned_at_required",
        ),
        CheckConstraint(
            "status <> 'contacting' OR first_contacted_at IS NOT NULL",
            name="contacted_at_required",
        ),
        CheckConstraint(
            "merged_into_id IS NULL OR merged_into_id <> id",
            name="merged_into_not_self",
        ),
        CheckConstraint(
            r"mobile IS NULL OR mobile ~ '^\+[1-9][0-9]{6,14}$'",
            name="mobile_e164",
        ),
        # (org_id, status, follow_up_due_at): "my tenant's due / overdue leads",
        # partial on live rows so soft-deleted rows do not bloat the range.
        Index(
            "ix_crm_lead_org_status_due",
            "org_id",
            "status",
            "follow_up_due_at",
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # Workload of one owner inside one tenant.
        Index("ix_crm_lead_org_owner_status", "org_id", "owner_user_id", "status"),
        # Phone lookup for in-tenant de-duplication; partial because walk-in and
        # outbound leads often arrive without a phone number.
        Index(
            "ix_crm_lead_org_mobile",
            "org_id",
            "mobile",
            postgresql_where=text("mobile IS NOT NULL"),
        ),
        # Fuzzy search on the raw company name: "GIN (company_name gin_trgm_ops)"
        # from the pg_trgm extension that migration 0001 installs into its own
        # "trgm" schema; the operator class is named explicitly, so the index
        # is declared identically whether or not the schema is on the
        # search_path, and `alembic check` compares like for like.
        Index(
            "ix_crm_lead_company_name_trgm",
            "company_name",
            postgresql_using="gin",
            postgresql_ops={"company_name": "trgm.gin_trgm_ops"},
        ),
        # Equality and anchored prefix search that needs no extension:
        # "company_name LIKE 'example%'" is served by this index alone, while
        # the trigram index above answers the infix pattern.
        Index(
            "ix_crm_lead_company_name_prefix",
            "company_name",
            postgresql_ops={"company_name": "text_pattern_ops"},
        ),
    )
    # -- behaviour used by the service layer and the tests ----------------
    def owner_required_violations(self) -> bool:
        """ORM mirror of CHECK ck_crm_lead_owner_required for one instance."""

        return self.status in OWNER_REQUIRED_STATUSES and self.owner_user_id is None

    @classmethod
    def owner_required_violations_query(cls):
        """SELECT id of every row violating the owner rule (application side)."""

        return select(cls.id).where(
            and_(
                cls.status.in_(OWNER_REQUIRED_STATUSES),
                cls.owner_user_id.is_(None),
            )
        )

    @staticmethod
    def normalize_mobile(raw: str) -> str:
        """Normalise a phone number to the stored E.164 form ``+<digits>``.

        Separators (spaces, dashes, parentheses) are dropped and an
        international prefix written as ``00`` becomes ``+``.  The result is
        what the ``mobile`` column stores, so de-duplication compares identical
        strings; CHECK ck_crm_lead_mobile_e164 enforces the final shape.
        """

        digits = "".join(ch for ch in raw if ch.isdigit())
        if raw.strip().startswith("00"):
            return "+" + digits[2:]
        return "+" + digits

    @classmethod
    def find_by_mobile(cls, session: Session, org_id: uuid.UUID, raw_mobile: str) -> list["Lead"]:
        """Live leads of one tenant whose phone equals the normalised value."""

        e164 = cls.normalize_mobile(raw_mobile)
        stmt = (
            select(cls)
            .where(
                cls.org_id == org_id,
                cls.mobile == e164,
                cls.deleted_at.is_(None),
            )
            .order_by(cls.created_at)
        )
        return list(session.scalars(stmt))

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"<Lead id={self.id} company={self.company_name!r} status={self.status!r}>"
