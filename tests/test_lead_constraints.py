"""CHECK constraints of ``crm_lead`` (acceptance criteria 2 and 3).

Every violating row is written with raw SQL (or through the ORM) and the
SQLSTATE plus the constraint name raised by PostgreSQL 16 are asserted, so a
green test proves that the *database* rejected the row - not that the ORM
merely stayed silent.
"""

from __future__ import annotations

import datetime as dt
import uuid

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from crm.models.lead import Lead

CHECK_VIOLATION = "23514"
OWNER_CHECK = "ck_crm_lead_owner_required"
SCORE_CHECK = "ck_crm_lead_initial_score_range"

INSERT_LEAD = text(
    "INSERT INTO crm_lead (org_id, source, company_name, status, owner_user_id,"
    "                      assigned_at, first_contacted_at, initial_score,"
    "                      disqualify_reason, mobile, merged_into_id)"
    " VALUES (:org_id, :source, :company_name, :status, :owner_user_id,"
    "         :assigned_at, :first_contacted_at, :initial_score,"
    "         :disqualify_reason, :mobile, :merged_into_id)"
)
UPDATE_SCORE = text("UPDATE crm_lead SET initial_score = :score WHERE id = :lead_id")


def _row(**overrides):
    row = {
        "org_id": uuid.uuid4(),
        "source": "referral",
        "company_name": "虚构赛博贸易有限公司",
        "status": "new",
        "owner_user_id": None,
        "assigned_at": None,
        "first_contacted_at": None,
        "initial_score": None,
        "disqualify_reason": None,
        "mobile": "+86138000000202",
        "merged_into_id": None,
    }
    row.update(overrides)
    return row


def _expect_check_violation(engine: Engine, statement, params: dict, constraint: str):
    """Run one statement that must be refused by a CHECK constraint."""

    with engine.connect() as conn:
        with pytest.raises(IntegrityError) as caught:
            conn.execute(statement, params)
        conn.rollback()
    err = caught.value.orig
    assert isinstance(err, psycopg.errors.CheckViolation), repr(err)
    assert err.sqlstate == CHECK_VIOLATION, str(err)
    assert err.diag.constraint_name == constraint, str(err)
    return err


def _insert(engine: Engine, connection=None, **overrides):
    """Insert one lead row with raw SQL and return the new primary key."""

    params = _row(**overrides)
    statement = text(INSERT_LEAD.text + " RETURNING id")
    if connection is not None:
        return connection.execute(statement, params).scalar_one()
    with engine.begin() as conn:
        return conn.execute(statement, params).scalar_one()


def _count(engine: Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM crm_lead")).scalar_one()


# ---------------------------------------------------------------------------
# AC 2: status=assigned with an empty owner_user_id is rejected by CHECK
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "status, extra",
    [
        ("assigned", {"assigned_at": dt.datetime.now(dt.timezone.utc)}),
        (
            "contacting",
            {
                "assigned_at": dt.datetime.now(dt.timezone.utc),
                "first_contacted_at": dt.datetime.now(dt.timezone.utc),
            },
        ),
        ("qualified", {}),
        ("converted", {}),
    ],
)
def test_owner_required_check_rejects_ownerless_lead(engine, migrated, status, extra):
    """AC2: an owner-required status without owner_user_id is refused."""

    before = _count(engine)
    _expect_check_violation(
        engine,
        INSERT_LEAD,
        _row(status=status, owner_user_id=None, **extra),
        OWNER_CHECK,
    )
    assert _count(engine) == before, "the rejected row must not be stored"


def test_owner_required_check_definition(engine, migrated):
    """The stored CHECK text names the four owner-required statuses."""

    with engine.connect() as conn:
        definition = conn.execute(
            text("SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                 "WHERE conname = :name"),
            {"name": OWNER_CHECK},
        ).scalar_one()
    assert "owner_user_id IS NULL" in definition
    for status in ("'assigned'", "'contacting'", "'qualified'", "'converted'"):
        assert status in definition


def test_ownerless_new_lead_is_accepted(engine, migrated):
    """A brand-new lead without an owner is the normal case."""

    _insert(engine, status="new", owner_user_id=None)
    assert _count(engine) == 1


def test_assigned_lead_with_owner_is_accepted(engine, migrated):
    _insert(
        engine,
        status="assigned",
        owner_user_id=uuid.uuid4(),
        assigned_at=dt.datetime.now(dt.timezone.utc),
    )
    assert _count(engine) == 1


def test_orm_guard_agrees_with_database(engine, migrated):
    """The ORM guard and the CHECK share one predicate."""

    from crm.models.lead import owner_required_violations

    guard = owner_required_violations()
    assert "owner_user_id IS NULL" in guard
    assert "'assigned'" in guard


def test_orm_can_clear_owner_only_when_check_blocks_it(session, engine, migrated):
    """Clearing the owner of an assigned lead is refused by the database."""

    lead_id = _insert(
        engine,
        status="assigned",
        owner_user_id=uuid.uuid4(),
        assigned_at=dt.datetime.now(dt.timezone.utc),
    )
    lead = session.get(Lead, lead_id)
    assert lead.owner_required_violations() is False
    lead.owner_user_id = None
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


# ---------------------------------------------------------------------------
# AC 3: initial_score -1 / 101 are rejected; 0 / 100 are accepted
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("score", [-1, 101, -32768, 32767])
def test_initial_score_out_of_range_rejected_on_insert(engine, migrated, score):
    """AC3: inserting a score outside 0..100 raises the CHECK."""

    before = _count(engine)
    _expect_check_violation(engine, INSERT_LEAD, _row(initial_score=score), SCORE_CHECK)
    assert _count(engine) == before


@pytest.mark.parametrize("score", [-1, 101])
def test_initial_score_out_of_range_rejected_on_update(engine, migrated, score):
    """AC3: updating an existing score outside 0..100 raises the CHECK."""

    lead_id = _insert(engine, source="walk_in", company_name="虚构起步公司", initial_score=55)
    _expect_check_violation(engine, UPDATE_SCORE, {"score": score, "lead_id": lead_id}, SCORE_CHECK)


@pytest.mark.parametrize("score", [0, 1, 59, 100, None])
def test_initial_score_boundaries_accepted(engine, migrated, score):
    """0, 100 and NULL are valid scores."""

    _insert(engine, initial_score=score)
    assert _count(engine) == 1


def test_initial_score_is_smallint(engine, migrated):
    with engine.connect() as conn:
        data_type = conn.execute(
            text("SELECT data_type FROM information_schema.columns "
                 "WHERE table_name = 'crm_lead' AND column_name = 'initial_score'")
        ).scalar_one()
    assert data_type == "smallint"


# ---------------------------------------------------------------------------
# The remaining CHECKs of crm_lead
# ---------------------------------------------------------------------------
def test_status_and_source_enums_are_enforced(engine, migrated):
    _expect_check_violation(engine, INSERT_LEAD, _row(status="won"), "ck_crm_lead_status_valid")
    _expect_check_violation(
        engine, INSERT_LEAD, _row(source="cold_call"), "ck_crm_lead_source_valid"
    )


def test_disqualify_reason_only_on_disqualified_rows(engine, migrated):
    _expect_check_violation(
        engine,
        INSERT_LEAD,
        _row(status="new", disqualify_reason="no_demand"),
        "ck_crm_lead_disqualify_reason_status",
    )
    _insert(engine, status="disqualified", disqualify_reason="duplicate")


def test_assigned_at_required_for_assigned_status(engine, migrated):
    _expect_check_violation(
        engine,
        INSERT_LEAD,
        _row(status="assigned", owner_user_id=uuid.uuid4(), assigned_at=None),
        "ck_crm_lead_assigned_at_required",
    )


def test_mobile_must_be_e164(engine, migrated):
    _expect_check_violation(
        engine, INSERT_LEAD, _row(mobile="138 0000 0000"), "ck_crm_lead_mobile_e164"
    )


def test_merged_into_cannot_point_to_itself(engine, migrated):
    with pytest.raises(IntegrityError) as caught:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO crm_lead (id, org_id, source, company_name, merged_into_id) "
                    "VALUES ('00000000-0000-0000-0000-000000000277', gen_random_uuid(), "
                    "        'event', '虚构活动公司', '00000000-0000-0000-0000-000000000277')"
                )
            )
    err = caught.value.orig
    assert isinstance(err, psycopg.errors.CheckViolation), repr(err)
    assert err.diag.constraint_name == "ck_crm_lead_merged_into_not_self"