"""Revision 0007: immutable artifact index linked to case evidence."""
from sqlalchemy import Column, ForeignKeyConstraint, Table, BigInteger, String, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID
from tracefault.db.schema_v0006 import metadata as previous
from tracefault.db.schema_v0001 import timestamp
metadata=previous.__class__(naming_convention=previous.naming_convention)
for table in previous.sorted_tables: table.to_metadata(metadata)
artifact_index=Table("artifact_index",metadata,
    Column("evidence_id",UUID(as_uuid=True),primary_key=True),
    Column("project_id",UUID(as_uuid=True),nullable=False),
    Column("case_execution_id",UUID(as_uuid=True),nullable=False),
    Column("content_sha256",String(64),nullable=False),
    Column("size_bytes",BigInteger,nullable=False),
    timestamp(),
    ForeignKeyConstraint(["project_id","evidence_id","case_execution_id"],
       ["evidence_objects.project_id","evidence_objects.id","evidence_objects.case_execution_id"]),
    CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'",name="sha256"),
    CheckConstraint("size_bytes BETWEEN 0 AND 16777216",name="size"))
