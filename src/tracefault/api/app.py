"""Minimal authenticated control-plane routes; no credential values are exposed."""
from typing import Annotated
from uuid import UUID
from fastapi import FastAPI, Header, HTTPException
from sqlalchemy import select
from tracefault.auth.jwt_auth import JWTConfig, authenticate, AuthenticationError
from tracefault.auth.rbac import principal_for_subject, authorize, AuthorizationError, Permission
from tracefault.db.models import tables as t


def create_app(engine, config: JWTConfig, *, workbench=None) -> FastAPI:
    app = FastAPI(title="TraceFault authentication boundary", version="3.0")

    def identity(conn, authorization):
        if not authorization:
            raise AuthenticationError("missing bearer")
        parts = authorization.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise AuthenticationError("invalid bearer")
        return principal_for_subject(conn, authenticate(parts[1], config))

    @app.exception_handler(AuthenticationError)
    async def auth_error(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=401, content={"detail":"Authentication required"},
                            headers={"WWW-Authenticate":"Bearer"})

    @app.exception_handler(AuthorizationError)
    async def permission_error(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=403, content={"detail":"Project permission denied"})

    @app.get("/api/v1/projects/{project_id}")
    def project(project_id: UUID, authorization: Annotated[str | None, Header()] = None):
        with engine.connect() as conn:
            actor = identity(conn, authorization)
            access = authorize(conn, actor, project_id, Permission.READ)
            p = t["projects"]
            row = conn.execute(select(p.c.id,p.c.name,p.c.slug).where(p.c.id == project_id)).mappings().one()
            return {**row, "tenant_id":access.tenant_id, "role":access.role}

    @app.get("/api/v1/projects/{project_id}/credentials")
    def credentials(project_id: UUID, authorization: Annotated[str | None, Header()] = None):
        with engine.connect() as conn:
            actor = identity(conn, authorization)
            authorize(conn, actor, project_id, Permission.CREDENTIAL_MANAGE)
            c = t["api_credentials_refs"]
            # Even administrators get IDs and provider only, never secret references.
            return [dict(row) for row in conn.execute(select(c.c.id,c.c.provider).where(c.c.project_id == project_id)).mappings()]

    @app.get("/api/v1/projects/{project_id}/permissions")
    def permissions(project_id: UUID, authorization: Annotated[str | None, Header()] = None):
        from tracefault.auth.rbac import ROLE_PERMISSIONS
        with engine.connect() as conn:
            access = authorize(conn, identity(conn, authorization), project_id, Permission.READ)
            return {"role":access.role, "permissions":sorted(ROLE_PERMISSIONS[access.role])}

    if workbench is not None:
        from tracefault.api.workbench import register
        register(app,engine,identity,workbench)
    return app
