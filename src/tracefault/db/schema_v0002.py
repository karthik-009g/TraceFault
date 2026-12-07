"""Revision 0002: explicit tenant/project membership, without changing 0001."""
from sqlalchemy import Column, ForeignKey, ForeignKeyConstraint, Table, Text, UniqueConstraint, CheckConstraint, Index
from sqlalchemy.dialects.postgresql import UUID
from tracefault.db.schema_v0001 import metadata as base_metadata, timestamp

# Copy rather than mutating the historical metadata used by migration 0001.
metadata = base_metadata.__class__(naming_convention=base_metadata.naming_convention)
for table in base_metadata.sorted_tables:
    table.to_metadata(metadata)

tenants = Table("tenants", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False, unique=True), timestamp(),
    CheckConstraint("length(trim(name)) > 0", name="name_nonblank"))
project_tenants = Table("project_tenants", metadata,
    Column("project_id", UUID(as_uuid=True), ForeignKey("projects.id", ondelete="RESTRICT"), primary_key=True),
    Column("tenant_id", UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
    UniqueConstraint("project_id", "tenant_id"), timestamp())
tenant_memberships = Table("tenant_memberships", metadata,
    Column("tenant_id", UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), primary_key=True),
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True),
    Column("role", Text, nullable=False), timestamp(),
    CheckConstraint("role IN ('MEMBER','ADMIN')", name="role_allowed"))
project_memberships = Table("project_memberships", metadata,
    Column("project_id", UUID(as_uuid=True), primary_key=True),
    Column("tenant_id", UUID(as_uuid=True), nullable=False),
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("role", Text, nullable=False), timestamp(),
    ForeignKeyConstraint(["project_id","tenant_id"], ["project_tenants.project_id","project_tenants.tenant_id"], ondelete="RESTRICT"),
    ForeignKeyConstraint(["tenant_id","user_id"], ["tenant_memberships.tenant_id","tenant_memberships.user_id"], ondelete="RESTRICT"),
    CheckConstraint("role IN ('VIEWER','REVIEWER','OPERATOR','ADMIN')", name="role_allowed"))
Index("ix_project_memberships_user", project_memberships.c.user_id)
AUTH_TABLES = (tenants, project_tenants, tenant_memberships, project_memberships)
