"""ORM models of the CRM core-object module."""

from crm.models.interaction import INTERACTION_LEAD_FK, INTERACTION_TABLE
from crm.models.lead import (
    Lead,
    LeadDisqualifyReason,
    LeadSource,
    LeadStatus,
    OWNER_REQUIRED_STATUSES,
)

__all__ = [
    "INTERACTION_LEAD_FK",
    "INTERACTION_TABLE",
    "Lead",
    "LeadDisqualifyReason",
    "LeadSource",
    "LeadStatus",
    "OWNER_REQUIRED_STATUSES",
]
