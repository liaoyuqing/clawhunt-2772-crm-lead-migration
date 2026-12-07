"""Conventions shared by every CRM table of the member-space platform."""

from crm.shared.base import Base, OrgScopedMixin, TimestampMixin, UUIDPrimaryKeyMixin

__all__ = [
    "Base",
    "OrgScopedMixin",
    "TimestampMixin",
    "UUIDPrimaryKeyMixin",
]
