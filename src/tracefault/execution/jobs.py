"""Redis wake-ups are disposable; PostgreSQL owns all job and lease state.

This is an internal trusted worker API. Never expose claim/fence methods to
untrusted clients. TF014/17 supply actual sandbox and invocation boundaries.
"""
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4
from sqlalchemy import select, func
from redis import Redis
from redis.exceptions import RedisError
from tracefault.auth.rbac import authorize, Permission, principal_for_subject
from tracefault.db.models import tables as t
from tracefault.db.repository import atomic
from tracefault.execution import lifecycle as lc
from tracefault.datasets.registry import _audit

class LeaseLost(RuntimeError): pass

@dataclass(frozen=True)
class Lease:
    run_id: UUID
    project_id: UUID
    token: UUID
    worker_id: str
    attempt: int

def _now(conn):
    return conn.scalar(select(func.clock_timestamp()))

def _seconds(value,maximum=3600):
    if type(value) is not int or not 1<=value<=maximum:
        raise ValueError("invalid duration")
    return timedelta(seconds=value)

def _job(conn,run_id):
    return conn.execute(select(t["run_jobs"]).where(t["run_jobs"].c.run_id==run_id).with_for_update()).mappings().one_or_none()

def _clear(status,**extra):
    return dict(status=status,lease_token=None,lease_until=None,worker_id=None,**extra)

def _set(conn,run_id,**values):
    conn.execute(t["run_jobs"].update().where(t["run_jobs"].c.run_id==run_id).values(**values))

def _actor(conn,run_id):
    q,u=t["run_requests"],t["users"]
    subject=conn.scalar(select(u.c.subject).join(q,q.c.actor_id==u.c.id).where(q.c.run_id==run_id))
    return principal_for_subject(conn,subject)

@atomic
def configure_pool(conn,name,capacity):
    if not isinstance(name,str) or not name.strip() or len(name)>128 or type(capacity) is not int or not 1<=capacity<=128:
        raise ValueError("invalid pool")
    # Administrative bootstrap only; changing capacity while jobs run is not supported.
    conn.execute(t["provider_pools"].insert().values(name=name,capacity=capacity))

@atomic
def enqueue(conn,actor,project_id,run_id,*,expected_revision,correlation_id,max_attempts=3):
    authorize(conn,actor,project_id,Permission.EXECUTE)
    if type(max_attempts) is not int or not 1<=max_attempts<=10: raise ValueError("invalid attempts")
    row=lc._managed(conn,project_id,run_id)
    original=conn.scalar(select(t["run_requests"].c.actor_id).where(t["run_requests"].c.run_id==run_id))
    if original!=actor.user_id: raise lc.LifecycleConflict("only original requester can enqueue")
    prior=conn.execute(select(t["run_jobs"]).where(t["run_jobs"].c.run_id==run_id)).mappings().one_or_none()
    if prior:
        if prior["max_attempts"]!=max_attempts: raise lc.LifecycleConflict("conflicting retry policy")
        return run_id
    if row["status"]!="VALIDATING": raise lc.LifecycleConflict("enqueue requires VALIDATING")
    provider=row["manifest"]["runtime"].get("provider") or "reference"
    if conn.scalar(select(t["provider_pools"].c.name).where(t["provider_pools"].c.name==provider)) is None:
        raise lc.LifecycleConflict("provider pool is not configured")
    lc.transition(conn,actor,project_id,run_id,"QUEUED",expected_revision=expected_revision,correlation_id=correlation_id,reason="durable enqueue")
    conn.execute(t["run_jobs"].insert().values(run_id=run_id,project_id=project_id,pool=provider,status="READY",max_attempts=max_attempts,available_at=_now(conn)))
    return run_id

class RedisWakeups:
    """At-least-once hints; never include prompts, credentials or case data."""
    def __init__(self,client:Redis,key="tracefault:jobs",capacity=4096):
        if type(capacity) is not int or capacity<1: raise ValueError("invalid queue capacity")
        self.client,self.key,self.capacity=client,key,capacity
    def publish(self,run_id):
        try:
            with self.client.pipeline(transaction=True) as p:
                # Coalesce hints atomically; PostgreSQL still owns eligibility.
                p.lrem(self.key,0,str(run_id))
                p.lpush(self.key,str(run_id))
                p.ltrim(self.key,0,self.capacity-1)
                p.execute()
            return True
        except RedisError:
            return False
    def pop(self):
        try:
            value=self.client.rpop(self.key)
            return UUID(value.decode() if isinstance(value,bytes) else value) if value else None
        except (RedisError,ValueError,TypeError):
            return None

def reconcile_delivery(engine,wakeups,limit=100):
    if type(limit) is not int or not 1<=limit<=1000: raise ValueError("invalid reconciliation limit")
    with engine.connect() as conn:
        j=t["run_jobs"]
        ids=conn.execute(select(j.c.run_id).where(j.c.status=="READY",j.c.available_at<=_now(conn)).order_by(j.c.available_at,j.c.run_id).limit(limit)).scalars().all()
    return sum(wakeups.publish(i) for i in ids)

def _system_audit(conn,row,action,details):
    # Service events retain requester linkage even if identity has been revoked.
    requester=conn.scalar(select(t["run_requests"].c.actor_id).where(t["run_requests"].c.run_id==row["run_id"]))
    conn.execute(t["audit_events"].insert().values(id=uuid4(),project_id=row["project_id"],actor_id=None,action=action,correlation_id=str(row["run_id"]),details={"run_id":str(row["run_id"]),"requester":str(requester),**details}))

def _terminate(conn,row,reason):
    r=lc._managed(conn,row["project_id"],row["run_id"])
    if r["status"] not in lc.TERMINAL:
        c=t["case_executions"]
        assessed=conn.scalar(select(func.count()).select_from(c).where(c.c.run_id==row["run_id"],c.c.execution_status=="COMPLETED",c.c.evaluation_status=="ASSESSED"))
        target="PARTIAL" if assessed and r["status"]=="PERSISTING" else "FAILED_INFRA"
        # Finalize from durable coverage only, never from a handler return.
        # The database transition guard checks exact recorded/assessed coverage.
        if assessed==r["expected_cases"] and target=="PARTIAL":
            target="COMPLETED"
        conn.execute(t["runs"].update().where(t["runs"].c.id==row["run_id"]).values(status=target,revision=r["revision"]+1))
        _system_audit(conn,row,"RUN_WORKER_TERMINATED",{"from":r["status"],"to":target,"revision":r["revision"]+1,"reason":reason})
    terminal=lc._managed(conn,row["project_id"],row["run_id"])["status"]
    state="DONE" if terminal=="COMPLETED" else "CANCELLED" if terminal=="CANCELLED" else "DEAD"
    _set(conn,row["run_id"],**_clear(state,last_error=reason))

@atomic
def claim(conn,run_id,worker_id,lease_seconds=30):
    duration=_seconds(lease_seconds)
    if not isinstance(worker_id,str) or not worker_id.strip() or len(worker_id)>128: raise ValueError("invalid worker")
    j,p=t["run_jobs"],t["provider_pools"]
    pool=conn.scalar(select(j.c.pool).where(j.c.run_id==run_id))
    if pool is None: return None
    capacity=conn.scalar(select(p.c.capacity).where(p.c.name==pool).with_for_update())
    row=_job(conn,run_id)
    now=_now(conn)
    if row["status"]!="READY" or row["available_at"]>now: return None
    r=lc._managed(conn,row["project_id"],run_id)
    if r["status"] in lc.TERMINAL:
        _set(conn,run_id,**_clear("CANCELLED" if r["status"]=="CANCELLED" else "DONE" if r["status"] in {"COMPLETED","PARTIAL"} else "DEAD"))
        return None
    from tracefault.auth.jwt_auth import AuthenticationError
    from tracefault.auth.rbac import AuthorizationError
    try:
        authorize(conn,_actor(conn,run_id),row["project_id"],Permission.EXECUTE)
    except (AuthenticationError,AuthorizationError):
        _terminate(conn,row,"AUTH_REVOKED")
        return None
    if row["attempt"]>=row["max_attempts"]:
        _terminate(conn,row,"ATTEMPTS_EXHAUSTED")
        return None
    active=conn.scalar(select(func.count()).select_from(j).where(j.c.pool==pool,j.c.status=="LEASED",j.c.lease_until>now))
    if active>=capacity: return None
    token=uuid4()
    _set(conn,run_id,status="LEASED",attempt=row["attempt"]+1,lease_token=token,worker_id=worker_id,lease_until=now+duration)
    _system_audit(conn,row,"JOB_CLAIMED",{"attempt":row["attempt"]+1})
    return Lease(run_id,row["project_id"],token,worker_id,row["attempt"]+1)

def _fence(conn,lease):
    row=_job(conn,lease.run_id)
    if row is None or row["project_id"]!=lease.project_id or row["status"]!="LEASED" or row["lease_token"]!=lease.token or row["worker_id"]!=lease.worker_id or row["attempt"]!=lease.attempt or row["lease_until"]<=_now(conn):
        raise LeaseLost("lease is expired or superseded")
    r=lc._managed(conn,lease.project_id,lease.run_id)
    if r["status"] in lc.TERMINAL: raise LeaseLost("run terminal")
    actor=_actor(conn,lease.run_id)
    authorize(conn,actor,lease.project_id,Permission.EXECUTE)
    return row,r,actor

@atomic
def heartbeat(conn,lease,seconds=30):
    _fence(conn,lease)
    _set(conn,lease.run_id,lease_until=_now(conn)+_seconds(seconds))

@atomic
def advance(conn,lease,target):
    _,r,actor=_fence(conn,lease)
    return lc.transition(conn,actor,lease.project_id,lease.run_id,target,expected_revision=r["revision"],correlation_id=str(lease.run_id),reason="leased worker transition")

@atomic
def record(conn,lease,case):
    _fence(conn,lease)
    if case.run_id!=lease.run_id: raise LeaseLost("case belongs to another run")
    return lc.record_case(conn,_actor(conn,lease.run_id),lease.project_id,case,correlation_id=str(lease.run_id))

@atomic
def finish(conn,lease):
    row,r,actor=_fence(conn,lease)
    if r["status"]!="PERSISTING": raise lc.LifecycleConflict("worker finalization requires persistence")
    result=lc.finalize(conn,actor,lease.project_id,lease.run_id,expected_revision=r["revision"],correlation_id=str(lease.run_id),reason="leased worker finalized")
    _set(conn,lease.run_id,**_clear("DONE" if result["status"] in {"COMPLETED","PARTIAL"} else "DEAD"))
    return result

def _retry_or_dead(conn,row,reason,delay):
    r=lc._managed(conn,row["project_id"],row["run_id"])
    if r["status"] in lc.TERMINAL:
        _set(conn,row["run_id"],**_clear("CANCELLED" if r["status"]=="CANCELLED" else "DONE" if r["status"] in {"COMPLETED","PARTIAL"} else "DEAD"))
    # Only retry before invocation, or fixture/replay whose handler is contractually resumable.
    elif row["attempt"]<row["max_attempts"] and (r["status"] in {"QUEUED","PREPARING_ENV"} or r["mode"] in {"FIXTURE","RECORDED_REPLAY"}):
        _set(conn,row["run_id"],**_clear("READY",available_at=_now(conn)+delay,last_error=reason))
        _system_audit(conn,row,"JOB_RETRY",{"reason":reason,"attempt":row["attempt"]})
    else:
        _terminate(conn,row,reason)

@atomic
def fail(conn,lease,retry_delay=1):
    row,_,_=_fence(conn,lease)
    _retry_or_dead(conn,row,"WORKER_ERROR",_seconds(retry_delay,300))

@atomic
def recover_expired(conn,limit=100,retry_delay=1):
    if type(limit) is not int or not 1<=limit<=1000: raise ValueError("invalid limit")
    j=t["run_jobs"]
    rows=conn.execute(select(j).where(j.c.status=="LEASED",j.c.lease_until<=_now(conn)).order_by(j.c.lease_until).limit(limit).with_for_update(skip_locked=True)).mappings().all()
    for row in rows: _retry_or_dead(conn,row,"LEASE_EXPIRED",_seconds(retry_delay,300))
    return len(rows)

@atomic
def cancel(conn,actor,project_id,run_id,expected_revision):
    authorize(conn,actor,project_id,Permission.EXECUTE)
    row=_job(conn,run_id)
    if row is None or row["project_id"]!=project_id: raise LookupError("job unavailable")
    result=lc.transition(conn,actor,project_id,run_id,"CANCELLED",expected_revision=expected_revision,correlation_id=str(run_id),reason="cancel queued work")
    _set(conn,run_id,**_clear("CANCELLED"))
    return result

class Worker:
    """One delivery cycle. Handler owns stage progression and heartbeat.

    Handler must be resumable, avoid unguarded side effects, and use fenced writes.
    A normal return without finalization is treated as a worker error.
    """
    def __init__(self,engine,wakeups,worker_id,handler,lease_seconds=30):
        self.engine,self.wakeups,self.worker_id,self.handler,self.lease_seconds=engine,wakeups,worker_id,handler,lease_seconds
    def tick(self):
        """Recover expired leases and reconcile delivery before a bounded work cycle."""
        with self.engine.begin() as conn:
            recover_expired(conn)
        reconcile_delivery(self.engine,self.wakeups)
        return self.once()
    def once(self):
        ident=self.wakeups.pop()
        if ident is None: return False
        with self.engine.begin() as conn:
            lease=claim(conn,ident,self.worker_id,self.lease_seconds)
        if lease is None: return False
        try:
            self.handler(self.engine,lease)
            with self.engine.begin() as conn:
                row=_job(conn,ident)
                if row["status"]=="LEASED" and row["lease_token"]==lease.token:
                    fail(conn,lease)
        except Exception:
            with self.engine.begin() as conn:
                try: fail(conn,lease)
                except LeaseLost: pass
            raise
        return True
