"""Revision 0005: PostgreSQL-authoritative work delivery and leases."""
from sqlalchemy import Column, ForeignKeyConstraint, Table, String, Integer, DateTime, Text, CheckConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from tracefault.db.schema_v0004 import metadata as previous

metadata = previous.__class__(naming_convention=previous.naming_convention)
for table in previous.sorted_tables:
    table.to_metadata(metadata)

provider_pools = Table("provider_pools", metadata,
    Column("name", String(128), primary_key=True),
    Column("capacity", Integer, nullable=False),
    CheckConstraint("capacity BETWEEN 1 AND 128",name="capacity"))

run_jobs = Table("run_jobs", metadata,
    Column("run_id", UUID(as_uuid=True), primary_key=True),
    Column("project_id", UUID(as_uuid=True), nullable=False),
    Column("pool", String(128), nullable=False),
    Column("status", String(16), nullable=False),
    Column("attempt", Integer, nullable=False, server_default=text("0")),
    Column("max_attempts", Integer, nullable=False),
    Column("available_at", DateTime(timezone=True), nullable=False),
    Column("lease_until", DateTime(timezone=True)),
    Column("lease_token", UUID(as_uuid=True)),
    Column("worker_id", Text),
    Column("last_error", String(64)),
    ForeignKeyConstraint(["project_id","run_id"],["runs.project_id","runs.id"],name="fk_job_run"),
    ForeignKeyConstraint(["run_id"],["run_requests.run_id"],name="fk_job_request"),
    ForeignKeyConstraint(["pool"],["provider_pools.name"]),
    CheckConstraint("status IN ('READY','LEASED','DONE','DEAD','CANCELLED')",name="status"),
    CheckConstraint("attempt >= 0 AND attempt <= max_attempts AND max_attempts BETWEEN 1 AND 10",name="attempts"),
    CheckConstraint("(status='LEASED' AND lease_until IS NOT NULL AND lease_token IS NOT NULL AND worker_id IS NOT NULL) OR (status<>'LEASED' AND lease_until IS NULL AND lease_token IS NULL AND worker_id IS NULL)",name="lease_fields"))
