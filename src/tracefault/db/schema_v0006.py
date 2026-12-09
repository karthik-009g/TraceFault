"""Revision 0006: durable conservative provider usage reservations."""
from sqlalchemy import Column, ForeignKeyConstraint, Table, String, BigInteger, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID
from tracefault.db.schema_v0005 import metadata as previous
metadata=previous.__class__(naming_convention=previous.naming_convention)
for table in previous.sorted_tables: table.to_metadata(metadata)
provider_budgets=Table("provider_budgets",metadata,
    Column("project_id",UUID(as_uuid=True),primary_key=True),
    Column("provider",String(128),primary_key=True),
    Column("cost_limit_micros",BigInteger,nullable=False),
    Column("token_limit",BigInteger,nullable=False),
    ForeignKeyConstraint(["project_id"],["projects.id"]),
    CheckConstraint("cost_limit_micros >= 0 AND token_limit >= 0",name="nonnegative"))
usage_reservations=Table("usage_reservations",metadata,
    Column("run_id",UUID(as_uuid=True),primary_key=True),
    Column("call_id",UUID(as_uuid=True),primary_key=True),
    Column("project_id",UUID(as_uuid=True),nullable=False),
    Column("provider",String(128),nullable=False),
    Column("reserved_micros",BigInteger,nullable=False),
    Column("reserved_tokens",BigInteger,nullable=False),
    Column("actual_micros",BigInteger),
    Column("actual_tokens",BigInteger),
    Column("status",String(16),nullable=False),
    ForeignKeyConstraint(["project_id","run_id"],["runs.project_id","runs.id"]),
    ForeignKeyConstraint(["project_id","provider"],["provider_budgets.project_id","provider_budgets.provider"]),
    CheckConstraint("reserved_micros >= 0 AND reserved_tokens > 0",name="reservation_positive"),
    CheckConstraint("actual_micros >= 0 AND actual_tokens >= 0",name="actual_nonnegative"),
    CheckConstraint("(status='RESERVED' AND actual_micros IS NULL AND actual_tokens IS NULL) OR (status IN ('SETTLED','OVERRUN') AND actual_micros IS NOT NULL AND actual_tokens IS NOT NULL)",name="settlement"))
