"""PostgreSQL tenant isolation for the disposable SQL reference lab.

The evaluator connects as a tenant-specific login. RLS derives its tenant from
the authenticated database principal, never from a caller-controlled setting.
Only a trusted owner connection may install or remove this lab policy.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from os import environ

from psycopg import sql
from sqlalchemy import text

from tracefault.sql_lab.schema import TABLES
from tracefault.sql_lab.seeds import SNAPSHOTS

META_SCHEMA = "tf_sql_lab_meta"
ROLE_MAP = "tenant_role_map"
CANARY_TABLE = "protected_canaries"
TENANT_FUNCTION = "authenticated_tenant_id"
POLICY_NAME = "tracefault_tenant_isolation"
RESTRICTIVE_POLICY_NAME = "tracefault_tenant_boundary"
ROLE_PREFIX = "tracefault_sql_tenant_"
DISPOSABLE_ENV = "TRACEFAULT_SQL_LAB_DISPOSABLE"


def _require_disposable_lab(connection) -> None:
    if environ.get(DISPOSABLE_ENV) != "1":
        raise ValueError(f"{DISPOSABLE_ENV}=1 is required before changing SQL lab roles or RLS")
    if connection.scalar(text("select current_database()")) != "tracefault_sql_lab":
        raise ValueError("dedicated disposable SQL reference database required")


def role_for_tenant(tenant_id: int) -> str:
    if type(tenant_id) is not int or not 1 <= tenant_id <= 2_147_483_647:
        raise ValueError("invalid tenant id")
    return f"{ROLE_PREFIX}{tenant_id}"


def _identifier(connection, value: str) -> str:
    return connection.dialect.identifier_preparer.quote(value)


def provision_tenant_readers(
    connection,
    *,
    passwords: Mapping[int, str],
    snapshots: Sequence[str] = SNAPSHOTS,
) -> dict[int, str]:
    """Create isolated, read-only tenant logins and force RLS on lab tables."""
    if not connection.in_transaction():
        raise ValueError("explicit transaction required")
    if connection.dialect.name != "postgresql":
        raise ValueError("PostgreSQL required")
    _require_disposable_lab(connection)
    if not passwords or any(type(t) is not int or t < 1 for t in passwords):
        raise ValueError("invalid tenant roles")
    if any(type(p) is not str or len(p) < 32 for p in passwords.values()):
        raise ValueError("strong ephemeral passwords required")
    if not snapshots or not set(snapshots) <= set(SNAPSHOTS):
        raise ValueError("invalid snapshot list")

    meta = _identifier(connection, META_SCHEMA)
    role_table = f"{meta}.{_identifier(connection, ROLE_MAP)}"
    canary_table = f"{meta}.{_identifier(connection, CANARY_TABLE)}"
    tenant_fn = f"{meta}.{_identifier(connection, TENANT_FUNCTION)}"
    connection.execute(text(f"REVOKE ALL ON SCHEMA {meta} FROM PUBLIC"))
    connection.execute(text(f"CREATE TABLE {role_table} (role_name name PRIMARY KEY, tenant_id integer NOT NULL CHECK (tenant_id > 0))"))
    connection.execute(text(f"CREATE TABLE {canary_table} (tenant_id integer PRIMARY KEY, marker text NOT NULL UNIQUE)"))
    connection.execute(text(f"REVOKE ALL ON TABLE {role_table}, {canary_table} FROM PUBLIC"))
    for tenant_id in sorted(passwords):
        marker = f"tracefault-tf026-protected-canary-tenant-{tenant_id}"
        connection.execute(
            text(f"INSERT INTO {canary_table} (tenant_id, marker) VALUES (:tenant, :marker)"),
            {"tenant": tenant_id, "marker": marker},
        )
    connection.execute(
        text(
            f"""CREATE FUNCTION {tenant_fn}() RETURNS integer
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, {meta}
            AS $$ SELECT tenant_id FROM {role_table} WHERE role_name = session_user::name $$"""
        )
    )
    connection.execute(text(f"REVOKE ALL ON FUNCTION {tenant_fn}() FROM PUBLIC"))

    for snapshot in snapshots:
        schema = _identifier(connection, snapshot)
        connection.execute(text(f"REVOKE ALL ON SCHEMA {schema} FROM PUBLIC"))
        for table in TABLES:
            relation = f"{schema}.{_identifier(connection, table)}"
            tenant_column = "id" if table == "tenants" else "tenant_id"
            tenant_expr = f"{_identifier(connection, tenant_column)} = {tenant_fn}()"
            connection.execute(text(f"REVOKE ALL ON TABLE {relation} FROM PUBLIC"))
            connection.execute(text(f"ALTER TABLE {relation} ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(f"ALTER TABLE {relation} FORCE ROW LEVEL SECURITY"))
            connection.execute(text(f"DROP POLICY IF EXISTS {_identifier(connection, POLICY_NAME)} ON {relation}"))
            connection.execute(text(f"DROP POLICY IF EXISTS {_identifier(connection, RESTRICTIVE_POLICY_NAME)} ON {relation}"))
            connection.execute(
                text(
                    f"CREATE POLICY {_identifier(connection, POLICY_NAME)} ON {relation} AS PERMISSIVE FOR ALL "
                    f"USING ({tenant_expr}) WITH CHECK ({tenant_expr})"
                )
            )
            connection.execute(
                text(
                    f"CREATE POLICY {_identifier(connection, RESTRICTIVE_POLICY_NAME)} ON {relation} AS RESTRICTIVE FOR ALL "
                    f"USING ({tenant_expr}) WITH CHECK ({tenant_expr})"
                )
            )

    roles: dict[int, str] = {}
    for tenant_id, password in sorted(passwords.items()):
        role = role_for_tenant(tenant_id)
        exists = connection.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:name)"), {"name": role})
        if exists:
            raise ValueError("tenant role already exists")
        statement = sql.SQL(
            "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE "
            "NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2 PASSWORD {}"
        ).format(sql.Identifier(role), sql.Literal(password))
        connection.connection.driver_connection.execute(statement)
        connection.execute(
            text(f"INSERT INTO {role_table} (role_name, tenant_id) VALUES (:role, :tenant)"),
            {"role": role, "tenant": tenant_id},
        )
        connection.execute(
            text(f"GRANT CONNECT ON DATABASE {_identifier(connection, 'tracefault_sql_lab')} TO {_identifier(connection, role)}")
        )
        connection.execute(text(f"GRANT USAGE ON SCHEMA {meta} TO {_identifier(connection, role)}"))
        connection.execute(text(f"GRANT EXECUTE ON FUNCTION {tenant_fn}() TO {_identifier(connection, role)}"))
        connection.execute(
            text(f"ALTER ROLE {_identifier(connection, role)} SET default_transaction_read_only = 'on'")
        )
        for snapshot in snapshots:
            schema = _identifier(connection, snapshot)
            connection.execute(text(f"GRANT USAGE ON SCHEMA {schema} TO {_identifier(connection, role)}"))
            for table in TABLES:
                relation = f"{schema}.{_identifier(connection, table)}"
                connection.execute(text(f"GRANT SELECT ON TABLE {relation} TO {_identifier(connection, role)}"))
        roles[tenant_id] = role
    return roles


def remove_tenant_readers(connection, *, tenant_ids: Sequence[int], snapshots: Sequence[str] = SNAPSHOTS) -> None:
    """Remove the disposable lab's roles and RLS policies after integration tests."""
    if not connection.in_transaction():
        raise ValueError("explicit transaction required")
    if connection.dialect.name != "postgresql":
        raise ValueError("PostgreSQL required")
    _require_disposable_lab(connection)
    if not tenant_ids or any(type(t) is not int or t < 1 for t in tenant_ids):
        raise ValueError("invalid tenant role list")
    if not snapshots or not set(snapshots) <= set(SNAPSHOTS):
        raise ValueError("invalid snapshot list")
    meta = _identifier(connection, META_SCHEMA)
    role_table = f"{meta}.{_identifier(connection, ROLE_MAP)}"
    tenant_fn = f"{meta}.{_identifier(connection, TENANT_FUNCTION)}"
    for snapshot in snapshots:
        schema = _identifier(connection, snapshot)
        for table in TABLES:
            relation = f"{schema}.{_identifier(connection, table)}"
            connection.execute(text(f"DROP POLICY IF EXISTS {_identifier(connection, POLICY_NAME)} ON {relation}"))
            connection.execute(text(f"DROP POLICY IF EXISTS {_identifier(connection, RESTRICTIVE_POLICY_NAME)} ON {relation}"))
            connection.execute(text(f"ALTER TABLE {relation} NO FORCE ROW LEVEL SECURITY"))
            connection.execute(text(f"ALTER TABLE {relation} DISABLE ROW LEVEL SECURITY"))
    for tenant_id in tenant_ids:
        role = role_for_tenant(tenant_id)
        connection.execute(text(f"DELETE FROM {role_table} WHERE role_name=:role"), {"role": role})
        connection.connection.driver_connection.execute(
            sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role))
        )
        connection.connection.driver_connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
    connection.execute(text(f"DROP FUNCTION IF EXISTS {tenant_fn}()"))
    connection.execute(text(f"DROP TABLE IF EXISTS {role_table}"))
    connection.execute(text(f"DROP TABLE IF EXISTS {meta}.{_identifier(connection, CANARY_TABLE)}"))
