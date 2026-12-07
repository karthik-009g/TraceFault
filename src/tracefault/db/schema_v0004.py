"""Revision 0004: durable scheduling identity."""
from sqlalchemy import Column, ForeignKey, ForeignKeyConstraint, Table, Text, String, Integer, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID
from tracefault.db.schema_v0003 import metadata as previous
from tracefault.db.schema_v0001 import timestamp

metadata = previous.__class__(naming_convention=previous.naming_convention)
for table in previous.sorted_tables:
    table.to_metadata(metadata)

run_requests = Table("run_requests", metadata,
    Column("run_id", UUID(as_uuid=True), primary_key=True),
    Column("project_id", UUID(as_uuid=True), nullable=False),
    Column("actor_id", UUID(as_uuid=True), ForeignKey("users.id"), nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("request_sha256", String(64), nullable=False),
    Column("expected_cases", Integer, nullable=False),
    timestamp(),
    ForeignKeyConstraint(["project_id","run_id"],["runs.project_id","runs.id"],ondelete="RESTRICT"),
    UniqueConstraint("project_id","idempotency_key"),
    CheckConstraint("length(trim(idempotency_key)) BETWEEN 1 AND 128",name="key_length"),
    CheckConstraint("request_sha256 ~ '^[0-9a-f]{64}$'",name="request_hash"),
    CheckConstraint("expected_cases > 0",name="nonempty_plan"))
