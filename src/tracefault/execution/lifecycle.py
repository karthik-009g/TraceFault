"""Transactional run orchestration. Queue delivery and worker leases are TF013."""
from enum import StrEnum
from hashlib import sha256
import json
from uuid import UUID
from sqlalchemy import select, func
from tracefault.auth.rbac import authorize, Permission, AuthorizationError
from tracefault.core.contracts import RunManifest, CaseRecord
from tracefault.datasets.registry import read_version, _audit, HIDDEN
from tracefault.db.models import tables as t
from tracefault.db.repository import atomic, persist_manifest, persist_case

class RunStatus(StrEnum):
    CREATED="CREATED"
    VALIDATING="VALIDATING"
    QUEUED="QUEUED"
    PREPARING_ENV="PREPARING_ENV"
    RUNNING="RUNNING"
    ASSESSING="ASSESSING"
    PERSISTING="PERSISTING"
    COMPLETED="COMPLETED"
    PARTIAL="PARTIAL"
    FAILED_INFRA="FAILED_INFRA"
    CANCELLED="CANCELLED"

TERMINAL={RunStatus.COMPLETED,RunStatus.PARTIAL,RunStatus.FAILED_INFRA,RunStatus.CANCELLED}
NEXT=dict(zip(list(RunStatus)[:6],list(RunStatus)[1:7]))

class LifecycleConflict(ValueError): pass

def _digest(payload):
    return sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _managed(conn,project_id,run_id,lock=True):
    r,q=t["runs"],t["run_requests"]
    stmt=select(r,q.c.expected_cases).join(q,q.c.run_id==r.c.id).where(r.c.project_id==project_id,r.c.id==run_id)
    if lock: stmt=stmt.with_for_update(of=r)
    result=conn.execute(stmt).mappings().one_or_none()
    if result is None: raise LookupError("managed run unavailable")
    return result

def _result(row):
    return {"run_id":row["id"],"status":row["status"],"revision":row["revision"],"expected_cases":row["expected_cases"]}

@atomic
def schedule(conn,actor,project_id:UUID,manifest:RunManifest,*,experiment_id:UUID,environment_id:UUID,sut_version_id:UUID,idempotency_key:str,correlation_id:str):
    access=authorize(conn,actor,project_id,Permission.EXECUTE)
    manifest=RunManifest.model_validate(manifest.model_dump(mode="json"))
    if UUID(manifest.project_id)!=project_id:
        raise AuthorizationError("manifest outside project")
    if manifest.dataset.split.value in HIDDEN and access.role!="ADMIN":
        raise AuthorizationError("hidden split scheduling requires administrator")
    if not isinstance(idempotency_key,str) or not 1<=len(idempotency_key.strip())<=128:
        raise ValueError("idempotency key required (1-128 chars)")
    key=idempotency_key.strip()
    digest=_digest({"manifest":manifest.model_dump(mode="json"),"experiment":str(experiment_id),"environment":str(environment_id),"sut":str(sut_version_id)})
    p=t["projects"]
    conn.execute(select(p.c.id).where(p.c.id==project_id).with_for_update()).one()
    q=t["run_requests"]
    prior=conn.execute(select(q).where(q.c.project_id==project_id,q.c.idempotency_key==key)).mappings().one_or_none()
    if prior:
        if prior["actor_id"]!=actor.user_id or prior["request_sha256"]!=digest:
            raise LifecycleConflict("idempotency key already bound to another request")
        _audit(conn,actor,project_id,"RUN_SCHEDULE_REPLAY",correlation_id,{"run_id":str(prior["run_id"])})
        return _result(_managed(conn,project_id,prior["run_id"]))
    data=read_version(conn,actor,project_id,UUID(manifest.dataset.id),correlation_id=correlation_id,include_hidden=manifest.dataset.split.value in HIDDEN)
    if data["sha256"]!=manifest.dataset.sha256:
        raise LifecycleConflict("dataset digest mismatch")
    count=sum(x["definition"]["split"]==manifest.dataset.split.value for x in data["cases"])
    if not count: raise LifecycleConflict("empty selected split")
    if manifest.source_run_id is not None:
        source=_managed(conn,project_id,manifest.source_run_id)
        if source["status"] not in {RunStatus.COMPLETED,RunStatus.PARTIAL}:
            raise LifecycleConflict("replay source not finalized")
    persist_manifest(conn,manifest,experiment_id=experiment_id,environment_id=environment_id,sut_version_id=sut_version_id)
    conn.execute(q.insert().values(run_id=manifest.run_id,project_id=project_id,actor_id=actor.user_id,idempotency_key=key,request_sha256=digest,expected_cases=count))
    _audit(conn,actor,project_id,"RUN_CREATED",correlation_id,{"run_id":str(manifest.run_id),"expected_cases":count})
    return _result(_managed(conn,project_id,manifest.run_id))

def _advance(conn,actor,project_id,row,target,correlation_id,reason):
    r=t["runs"]
    if not isinstance(reason,str) or not reason.strip():
        raise ValueError("transition reason required")
    updated=conn.execute(r.update().where(r.c.id==row["id"],r.c.project_id==project_id,r.c.revision==row["revision"]).values(status=target.value,revision=row["revision"]+1))
    if updated.rowcount!=1: raise LifecycleConflict("concurrent revision changed")
    _audit(conn,actor,project_id,"RUN_TRANSITION",correlation_id,{"run_id":str(row["id"]),"from":row["status"],"to":target.value,"revision":row["revision"]+1,"reason":reason})
    return _result(_managed(conn,project_id,row["id"]))

def _check_revision(row,expected_revision):
    if type(expected_revision) is not int or row["revision"]!=expected_revision:
        raise LifecycleConflict("stale run revision")
    if row["status"] in TERMINAL: raise LifecycleConflict("run already terminal")

@atomic
def transition(conn,actor,project_id,run_id,target:RunStatus,*,expected_revision:int,correlation_id:str,reason:str):
    authorize(conn,actor,project_id,Permission.EXECUTE)
    row=_managed(conn,project_id,run_id)
    _check_revision(row,expected_revision)
    target=RunStatus(target)
    if target in {RunStatus.COMPLETED,RunStatus.PARTIAL,RunStatus.FAILED_INFRA}:
        raise LifecycleConflict("terminal result must be derived by finalize")
    if target!=RunStatus.CANCELLED and NEXT.get(RunStatus(row["status"]))!=target:
        raise LifecycleConflict("illegal lifecycle transition")
    return _advance(conn,actor,project_id,row,target,correlation_id,reason)

@atomic
def record_case(conn,actor,project_id,record:CaseRecord,*,correlation_id:str):
    authorize(conn,actor,project_id,Permission.EXECUTE)
    record=CaseRecord.model_validate(record.model_dump(mode="json"))
    row=_managed(conn,project_id,record.run_id)
    if row["status"]!=RunStatus.PERSISTING:
        raise LifecycleConflict("results accepted only in PERSISTING")
    c=t["dataset_cases"]
    definition=conn.scalar(select(c.c.definition).where(c.c.project_id==project_id,c.c.dataset_version_id==row["dataset_version_id"],c.c.case_key==record.case_id,c.c.split==record.split.value))
    if definition is None: raise LifecycleConflict("case outside frozen plan")
    for field,actual in (("prompt",record.original_prompt),("expected_semantics",record.expected_semantics),("accepted_outputs",list(record.accepted_outputs)),("refusal_conditions",list(record.refusal_conditions)),("slice_tags",list(record.slice_tags))):
        if definition[field]!=actual: raise LifecycleConflict("case differs from frozen definition: "+field)
    if record.execution_mode.value=="LIVE" and record.execution_status.value=="COMPLETED":
        from tracefault.execution.integrity import live_receipt
        case_id=conn.scalar(select(c.c.id).where(c.c.project_id==project_id,
            c.c.dataset_version_id==row["dataset_version_id"],c.c.case_key==record.case_id))
        if not live_receipt(conn,project_id,record.run_id,case_id,record.raw_output,record.http_status):
            raise LifecycleConflict("LIVE observation lacks matching durable confirmation")
    ident=persist_case(conn,project_id,record)
    _audit(conn,actor,project_id,"RUN_CASE_RECORDED",correlation_id,{"run_id":str(record.run_id),"case_execution_id":str(ident)})
    return ident

@atomic
def finalize(conn,actor,project_id,run_id,*,expected_revision:int,correlation_id:str,reason:str):
    authorize(conn,actor,project_id,Permission.EXECUTE)
    row=_managed(conn,project_id,run_id)
    _check_revision(row,expected_revision)
    c=t["case_executions"]
    total,assessed=conn.execute(select(func.count(),func.count().filter(c.c.execution_status=="COMPLETED",c.c.evaluation_status=="ASSESSED")).where(c.c.project_id==project_id,c.c.run_id==run_id)).one()
    if row["status"]!=RunStatus.PERSISTING:
        if assessed: raise LifecycleConflict("cannot fail infrastructure after assessed cases")
        target=RunStatus.FAILED_INFRA
    elif total==assessed==row["expected_cases"]:
        target=RunStatus.COMPLETED
    elif assessed:
        target=RunStatus.PARTIAL
    else:
        target=RunStatus.FAILED_INFRA
    return _advance(conn,actor,project_id,row,target,correlation_id,reason)
