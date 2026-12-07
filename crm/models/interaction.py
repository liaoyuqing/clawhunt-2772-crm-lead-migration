"""Metadata holder: ``crm_interaction.lead_id`` foreign key (S2-CRM-005).

The ``crm_interaction`` table, together with its other columns, is delivered
by the CRM interaction ticket; this ticket only adds the ``lead_id`` column
(when missing) and its foreign key to ``crm_lead`` with ``ON DELETE SET
NULL`` so that physically deleting a lead never deletes the sales history,
plus the table / column comments that mark which lead a touch point belongs
to.

The table is intentionally **not** declared as an ORM model: ``alembic
check`` compares the ORM metadata with the database, and a partial model of a
table owned by another ticket would report false drift.  The database-side
names are kept here so the migrations and any later ticket agree on them.
"""

INTERACTION_TABLE = "crm_interaction"
INTERACTION_LEAD_FK = "fk_crm_interaction_lead_id_crm_lead"
INTERACTION_TABLE_COMMENT = "Touch points (calls, chats, visits) logged by the CRM"
LEAD_ID_COMMENT = "CRM lead this interaction belongs to (see crm_lead)"

__all__ = [
    "INTERACTION_TABLE",
    "INTERACTION_LEAD_FK",
    "INTERACTION_TABLE_COMMENT",
    "LEAD_ID_COMMENT",
]
