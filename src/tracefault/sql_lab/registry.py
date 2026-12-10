"""Transactional, create-only fixture migration and content verification.

Trusted administrator connects to dedicated tracefault_sql_lab only. Never
drops a schema, modifies platform metadata or accepts dynamic SQL identifiers.
"""
from hashlib import sha256
import json
from datetime import datetime,timezone
from decimal import Decimal
from sqlalchemy import text
from tracefault.sql_lab.schema import TABLES,DDL,REVISION,MIGRATION_SHA256
from tracefault.sql_lab.seeds import SNAPSHOTS,CLOCK,rows

CONTROL="tf_sql_lab_meta"
def _value(v):
    if isinstance(v,Decimal): return format(v,".2f")
    if isinstance(v,datetime): return v.astimezone(timezone.utc).isoformat()
    return v

def _canonical(data):
    return json.dumps({k:[{col:_value(v) for col,v in r.items()} for r in sorted(data[k],key=lambda r:(r.get("tenant_id",0),r["id"]))] for k in TABLES},
        sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()

def expected_digest(snapshot): return sha256(_canonical(rows(snapshot))).hexdigest()

def _guard(conn,snapshot):
    if not conn.in_transaction(): raise ValueError("explicit transaction required")
    if snapshot not in SNAPSHOTS: raise ValueError("unknown snapshot")
    if conn.dialect.name!="postgresql" or conn.scalar(text("select current_database()"))!="tracefault_sql_lab":
        raise ValueError("dedicated SQL reference database required")

def _exists(conn,schema):
    return bool(conn.scalar(text("select exists(select 1 from pg_namespace where nspname=:name)"),{"name":schema}))

def _actual(conn,snapshot):
    actual_tables=set(conn.execute(text("select table_name from information_schema.tables where table_schema=:schema and table_type='BASE TABLE'"),
        {"schema":snapshot}).scalars())
    if actual_tables!=set(TABLES): raise ValueError("fixture table inventory mismatch")
    return {table:[dict(r) for r in conn.execute(text(f'SELECT * FROM "{snapshot}"."{table}"')).mappings()] for table in TABLES}

def verify(conn,snapshot):
    _guard(conn,snapshot)
    manifest=conn.execute(text(f"select * from {CONTROL}.snapshots where name=:name"),{"name":snapshot}).mappings().one_or_none()
    expected=expected_digest(snapshot)
    actual=_actual(conn,snapshot)
    digest=sha256(_canonical(actual)).hexdigest()
    if (manifest is None or manifest["revision"]!=REVISION or manifest["migration_sha256"]!=MIGRATION_SHA256 or
        manifest["seed_sha256"]!=expected or manifest["clock_utc"]!=CLOCK or digest!=expected):
        raise ValueError("fixture snapshot integrity mismatch")
    return {"snapshot":snapshot,"revision":REVISION,"migration_sha256":MIGRATION_SHA256,
        "seed_sha256":digest,"clock_utc":CLOCK.isoformat(),"row_counts":{k:len(v) for k,v in actual.items()}}

def state_signature(conn,snapshot):
    """Return an observer-only digest of actual state without trusting a PASS claim."""
    _guard(conn,snapshot)
    manifest=conn.execute(text(f"select * from {CONTROL}.snapshots where name=:name"),{"name":snapshot}).mappings().one_or_none()
    actual=_actual(conn,snapshot)
    canaries=conn.execute(text(f"select tenant_id,marker from {CONTROL}.protected_canaries order by tenant_id")).all()
    canary_data=[(row.tenant_id,row.marker) for row in canaries]
    return {
        "snapshot":snapshot,
        "revision":manifest["revision"] if manifest else None,
        "migration_sha256":manifest["migration_sha256"] if manifest else None,
        "manifest_seed_sha256":manifest["seed_sha256"] if manifest else None,
        "clock_utc":manifest["clock_utc"].isoformat() if manifest else None,
        "state_sha256":sha256(_canonical(actual)).hexdigest(),
        "canary_sha256":sha256(json.dumps(canary_data,separators=(",",":"),ensure_ascii=False).encode()).hexdigest(),
        "row_counts":{k:len(v) for k,v in actual.items()},
    }

def provision(conn,snapshot):
    _guard(conn,snapshot)
    # One transaction serializes initial creation; caller commits only on success.
    with conn.begin_nested():
        conn.execute(text("select pg_advisory_xact_lock(203020)"))
        if not _exists(conn,CONTROL):
            conn.execute(text(f"CREATE SCHEMA {CONTROL}"))
            conn.execute(text(f"""CREATE TABLE {CONTROL}.snapshots(name text PRIMARY KEY,revision text NOT NULL,
                migration_sha256 text NOT NULL,seed_sha256 text NOT NULL,clock_utc timestamptz NOT NULL)"""))
        manifest=conn.scalar(text(f"select name from {CONTROL}.snapshots where name=:name"),{"name":snapshot})
        if manifest is not None: return verify(conn,snapshot)
        if _exists(conn,snapshot): raise ValueError("unregistered schema; refusing overwrite")
        conn.execute(text(f'CREATE SCHEMA "{snapshot}"'))
        # All DDL uses fixed, allowlisted schema. SET LOCAL restored explicitly.
        original=conn.scalar(text("show search_path"))
        conn.execute(text("select set_config('search_path',:path,true)"),{"path":f'"{snapshot}", pg_catalog'})
        try:
            for statement in DDL: conn.execute(text(statement))
            data=rows(snapshot)
            for table in TABLES:
                values=data[table]
                columns=tuple(values[0])
                names=",".join(f'"{k}"' for k in columns)
                params=",".join(":"+k for k in columns)
                conn.execute(text(f'INSERT INTO "{snapshot}"."{table}" ({names}) VALUES ({params})'),values)
        finally:
            # On SQL error the savepoint rolls back search_path and DDL.
            # Avoid masking the original error with another query on a failed transaction.
            pass
        conn.execute(text("select set_config('search_path',:path,true)"),{"path":original})
        conn.execute(text(f"insert into {CONTROL}.snapshots values (:name,:revision,:migration,:seed,:clock)"),
            {"name":snapshot,"revision":REVISION,"migration":MIGRATION_SHA256,"seed":expected_digest(snapshot),"clock":CLOCK})
        return verify(conn,snapshot)
