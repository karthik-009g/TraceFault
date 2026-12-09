"""Revision 0008: scoped OTel span identities and artifact lineage."""
from sqlalchemy import Column, Table, String, BigInteger, ForeignKeyConstraint, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from tracefault.db.schema_v0007 import metadata as previous

metadata=previous.__class__(naming_convention=previous.naming_convention)
for table in previous.sorted_tables:
    table.to_metadata(metadata)

trace_identity=Table("trace_identity",metadata,
    Column("span_id",UUID(as_uuid=True),primary_key=True),
    Column("project_id",UUID(as_uuid=True),nullable=False),
    Column("case_execution_id",UUID(as_uuid=True),nullable=False),
    Column("correlation_id",UUID(as_uuid=True),nullable=False),
    Column("otel_trace_id",String(32),nullable=False),
    Column("otel_span_id",String(16),nullable=False),
    Column("start_ns",BigInteger,nullable=False),
    Column("end_ns",BigInteger,nullable=False),
    Column("status",String(8),nullable=False),
    Column("missing_evidence",JSONB,nullable=False),
    ForeignKeyConstraint(["project_id","span_id","case_execution_id"],
        ["trace_spans.project_id","trace_spans.id","trace_spans.case_execution_id"]),
    UniqueConstraint("project_id","span_id","case_execution_id"),
    UniqueConstraint("project_id","otel_trace_id","otel_span_id"),
    CheckConstraint("otel_trace_id ~ '^[0-9a-f]{32}$' AND otel_trace_id <> repeat('0',32)",name="trace_hex"),
    CheckConstraint("otel_span_id ~ '^[0-9a-f]{16}$' AND otel_span_id <> repeat('0',16)",name="span_hex"),
    CheckConstraint("start_ns > 0 AND end_ns >= start_ns",name="time_order"),
    CheckConstraint("status IN ('OK','ERROR','UNSET')",name="status"))
trace_evidence_links=Table("trace_evidence_links",metadata,
    Column("span_id",UUID(as_uuid=True),primary_key=True),
    Column("evidence_id",UUID(as_uuid=True),primary_key=True),
    Column("project_id",UUID(as_uuid=True),nullable=False),
    Column("case_execution_id",UUID(as_uuid=True),nullable=False),
    ForeignKeyConstraint(["project_id","span_id","case_execution_id"],
        ["trace_identity.project_id","trace_identity.span_id","trace_identity.case_execution_id"]),
    ForeignKeyConstraint(["project_id","evidence_id","case_execution_id"],
        ["evidence_objects.project_id","evidence_objects.id","evidence_objects.case_execution_id"]),
    ForeignKeyConstraint(["evidence_id"],["artifact_index.evidence_id"]))
