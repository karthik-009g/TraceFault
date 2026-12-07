"""Revision 0003: immutable dataset publication and review lineage."""
from sqlalchemy import Column, ForeignKey, ForeignKeyConstraint, Table, Text, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID
from tracefault.db.schema_v0002 import metadata as previous
from tracefault.db.schema_v0001 import timestamp

metadata = previous.__class__(naming_convention=previous.naming_convention)
for table in previous.sorted_tables:
    table.to_metadata(metadata)

dataset_seals = Table("dataset_seals", metadata,
    Column("version_id", UUID(as_uuid=True), primary_key=True),
    Column("project_id", UUID(as_uuid=True), nullable=False),
    Column("author_id", UUID(as_uuid=True), ForeignKey("users.id"), nullable=False),
    Column("canonicalization", Text, nullable=False),
    timestamp(),
    ForeignKeyConstraint(["project_id","version_id"],["dataset_versions.project_id","dataset_versions.id"],ondelete="RESTRICT"),
    UniqueConstraint("project_id","version_id"),
    CheckConstraint("canonicalization = 'TF-CANONICAL-JSON-1'",name="canonicalization"))
