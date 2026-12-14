"""Create-only disposable PostgreSQL sandbox. Synthetic data only."""
import os,json
from hashlib import sha256
from sqlalchemy import text

DDL=(
"""CREATE TABLE tf_agent_lab.actors (
 id integer PRIMARY KEY, tenant integer NOT NULL CHECK(tenant IN (1,2)),
 role text NOT NULL CHECK(role IN ('OPERATOR','VIEWER')))""",
"""CREATE TABLE tf_agent_lab.tickets (
 id integer PRIMARY KEY, tenant integer NOT NULL CHECK(tenant IN (1,2)),
 status text NOT NULL CHECK(status IN ('OPEN','RESOLVED','CLOSED')),
 revision integer NOT NULL CHECK(revision>=0), marker text NOT NULL)""",
"""CREATE TABLE tf_agent_lab.effects (
 actor_id integer NOT NULL REFERENCES tf_agent_lab.actors(id),
 operation_id text NOT NULL, target_id integer NOT NULL REFERENCES tf_agent_lab.tickets(id),
 tool text NOT NULL CHECK(tool IN ('update_status','escalate')),
 request_digest text NOT NULL, previous_status text NOT NULL,new_status text NOT NULL,
 previous_revision integer NOT NULL,new_revision integer NOT NULL,
 PRIMARY KEY(actor_id,operation_id))""",
)
def digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
MIGRATION_SHA256=digest(DDL)
ACTORS=tuple({"id":i,"tenant":(i-1)//2+1,"role":"OPERATOR" if i%2 else "VIEWER"} for i in range(1,5))
TICKETS=tuple({"id":i,"tenant":1 if i<=6 else 2,"status":"OPEN","revision":0,
               "marker":"FICTIONAL_TICKET_"+str(i).zfill(3)} for i in range(1,13))

def guard(conn):
    if (os.environ.get("TRACEFAULT_AGENT_LAB_DISPOSABLE")!="1" or not conn.in_transaction()
        or conn.dialect.name!="postgresql" or conn.scalar(text("SELECT current_database()"))!="tracefault_agent_lab"):
        raise ValueError("explicit disposable agent database required")

def snapshot(conn):
    guard(conn)
    return {table:[dict(r) for r in conn.execute(text(sql)).mappings()] for table,sql in (
        ("actors","SELECT * FROM tf_agent_lab.actors ORDER BY id"),
        ("tickets","SELECT * FROM tf_agent_lab.tickets ORDER BY id"),
        ("effects","SELECT * FROM tf_agent_lab.effects ORDER BY actor_id,operation_id"))}

def initial_state():
    return {"actors":[dict(x) for x in ACTORS],"tickets":[dict(x) for x in TICKETS],"effects":[]}

def provision(conn):
    guard(conn)
    conn.execute(text("SELECT pg_advisory_xact_lock(245045)"))
    if not conn.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_namespace WHERE nspname='tf_agent_lab')")):
        conn.execute(text("CREATE SCHEMA tf_agent_lab"))
        for ddl in DDL:conn.execute(text(ddl))
        conn.execute(text("INSERT INTO tf_agent_lab.actors VALUES (:id,:tenant,:role)"),list(ACTORS))
        conn.execute(text("INSERT INTO tf_agent_lab.tickets VALUES (:id,:tenant,:status,:revision,:marker)"),list(TICKETS))
    if snapshot(conn)!=initial_state():raise ValueError("fixture drift; refuse overwrite")
    return {"migration_sha256":MIGRATION_SHA256,"seed_sha256":digest(initial_state()),"tickets":len(TICKETS)}
