"""Database-derived authorization. JWT role claims are never trusted."""
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID
from sqlalchemy import select
from tracefault.db.models import tables as t
from tracefault.auth.jwt_auth import AuthenticationError


class AuthorizationError(Exception):
    pass


class Permission(StrEnum):
    READ = "READ"
    REVIEW = "REVIEW"
    EXECUTE = "EXECUTE"
    CREDENTIAL_USE = "CREDENTIAL_USE"
    CREDENTIAL_MANAGE = "CREDENTIAL_MANAGE"
    MEMBERSHIP_MANAGE = "MEMBERSHIP_MANAGE"


ROLE_PERMISSIONS = {
    "VIEWER": frozenset({Permission.READ}),
    "REVIEWER": frozenset({Permission.READ, Permission.REVIEW}),
    "OPERATOR": frozenset({Permission.READ, Permission.EXECUTE, Permission.CREDENTIAL_USE}),
    "ADMIN": frozenset(Permission),
}


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    subject: str


@dataclass(frozen=True)
class ProjectAccess:
    principal: Principal
    tenant_id: UUID
    project_id: UUID
    role: str
    tenant_role: str


def principal_for_subject(conn, subject: str) -> Principal:
    u = t["users"]
    row = conn.execute(select(u.c.id, u.c.subject).where(u.c.subject == subject, u.c.active.is_(True))).one_or_none()
    if row is None:
        raise AuthenticationError("unknown or inactive identity")
    return Principal(row.id, row.subject)


def authorize(conn, principal: Principal, project_id: UUID, permission: Permission) -> ProjectAccess:
    p, m, tm, u = (t[k] for k in ("project_tenants","project_memberships","tenant_memberships","users"))
    stmt = select(m.c.role, m.c.tenant_id, tm.c.role.label("tenant_role")).select_from(
        m.join(p, (m.c.project_id == p.c.project_id) & (m.c.tenant_id == p.c.tenant_id))
        .join(tm, (m.c.tenant_id == tm.c.tenant_id) & (m.c.user_id == tm.c.user_id))
        .join(u, m.c.user_id == u.c.id)
    ).where(m.c.project_id == project_id, m.c.user_id == principal.user_id,
            u.c.subject == principal.subject, u.c.active.is_(True))
    row = conn.execute(stmt).one_or_none()
    if row is None or permission not in ROLE_PERMISSIONS.get(row.role, frozenset()):
        raise AuthorizationError("project permission denied")
    return ProjectAccess(principal, row.tenant_id, project_id, row.role, row.tenant_role)


def credential_reference(conn, principal: Principal, project_id: UUID, credential_id: UUID, provider: str) -> str:
    authorize(conn, principal, project_id, Permission.CREDENTIAL_USE)
    c = t["api_credentials_refs"]
    result = conn.scalar(select(c.c.secret_ref).where(c.c.project_id == project_id,
                         c.c.id == credential_id, c.c.provider == provider))
    if result is None:
        raise AuthorizationError("credential unavailable in project scope")
    return result
