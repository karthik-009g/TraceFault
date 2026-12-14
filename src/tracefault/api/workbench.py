"""TF065/067–069 project-scoped workbench routes.

Existing authorization, registry, queue and artifact services remain the
authority. This API supports the explicit local fixture execution profile only.
"""
from dataclasses import dataclass
from hashlib import sha256
from typing import Annotated
from uuid import UUID,uuid4
from fastapi import Header,Query,Request,Response,HTTPException
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import Field
from sqlalchemy import select,func
from sqlalchemy.exc import IntegrityError
from tracefault.auth.rbac import authorize,Permission,AuthorizationError
from tracefault.core.contracts import Contract,NonBlank,StrictInt
from tracefault.datasets.contracts import DatasetDraft,AnnotationDraft
from tracefault.datasets import registry
from tracefault.db.models import tables as t
from tracefault.execution import lifecycle,jobs
from tracefault.artifacts import registry as artifacts
from tracefault.artifacts.store import ArtifactError,FileStore
from tracefault.traces import registry as traces
from tracefault.api import fixture_profile as profile

Auth=Annotated[str|None,Header()]
Key=Annotated[str,Header(alias="Idempotency-Key",min_length=1,max_length=128)]
Limit=Annotated[int,Query(ge=1,le=100)]
Offset=Annotated[int,Query(ge=0,le=10000)]
class Publish(Contract):
    name:Annotated[NonBlank,Field(max_length=120)]
    dataset:DatasetDraft

class Experiment(Contract):
    name:Annotated[NonBlank,Field(max_length=120)]
    dataset_version_id:UUID
    seed:StrictInt

class Submit(Contract):
    experiment_id:UUID

class Cancel(Contract):
    expected_revision:Annotated[StrictInt,Field(ge=0)]

@dataclass(frozen=True)
class Settings:
    store:FileStore
    wakeups:jobs.RedisWakeups
    lock_hash:str

def _page(conn,stmt,limit,offset):
    rows=conn.execute(stmt.limit(limit+1).offset(offset)).mappings().all()
    return {"items":[dict(r) for r in rows[:limit]],"offset":offset,"limit":limit,"has_more":len(rows)>limit}

def _visible(access,stmt,runs):
    if access.role not in {"ADMIN","REVIEWER"}:
        stmt=stmt.where(runs.c.manifest["dataset"]["split"].astext.notin_(tuple(registry.HIDDEN)))
    return stmt

def _run(conn,actor,project,run_id):
    access=authorize(conn,actor,project,Permission.READ)
    r=t["runs"]
    row=conn.execute(select(r).where(r.c.project_id==project,r.c.id==run_id)).mappings().one_or_none()
    if row is None:raise LookupError("run unavailable")
    if row["manifest"]["dataset"]["split"] in registry.HIDDEN and access.role not in {"ADMIN","REVIEWER"}:
        raise AuthorizationError("hidden run")
    return row

def _case(conn,actor,project,case_id):
    ce=t["case_executions"]
    row=conn.execute(select(ce).where(ce.c.project_id==project,ce.c.id==case_id)).mappings().one_or_none()
    if row is None:
        authorize(conn,actor,project,Permission.READ);raise LookupError("case unavailable")
    _run(conn,actor,project,row["run_id"])
    return row

def register(app,engine,identity,settings:Settings):
    prefix="/api/v1/projects"
    def corr(request):return request.state.correlation_id

    @app.middleware("http")
    async def boundaries(request,call_next):
        request.state.correlation_id=str(uuid4())
        # The fixture workbench accepts bearer headers only; no auth cookies or
        # cross-origin grants. Never reflect raw exception input in responses.
        if request.method not in {"GET","HEAD","OPTIONS"} and (request.headers.get("sec-fetch-site")=="cross-site" or (request.headers.get("origin") is not None and request.headers["origin"]!=str(request.base_url).rstrip("/"))):
            response=JSONResponse(status_code=403,content={"code":"CROSS_ORIGIN_DENIED","detail":"Cross-origin mutation denied","correlation_id":corr(request)})
        else:response=await call_next(request)
        response.headers["X-Correlation-ID"]=corr(request)
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    def error(status,code,detail):
        async def handler(request,exc):
            return JSONResponse(status_code=status,content={"code":code,"detail":detail,"correlation_id":corr(request)})
        return handler
    app.add_exception_handler(RequestValidationError,error(422,"INVALID_REQUEST","Request validation failed"))
    app.add_exception_handler(ValueError,error(422,"INVALID_INPUT","Input or integrity validation failed"))
    app.add_exception_handler(LookupError,error(404,"NOT_FOUND","Scoped resource unavailable"))
    app.add_exception_handler(lifecycle.LifecycleConflict,error(409,"CONFLICT","Lifecycle or idempotency conflict"))
    app.add_exception_handler(IntegrityError,error(409,"CONFLICT","Resource conflicts with persisted state"))
    app.add_exception_handler(ArtifactError,error(409,"EVIDENCE_UNAVAILABLE","Evidence unavailable or integrity check failed"))

    @app.get(prefix)
    def projects(authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.connect() as c:
            actor=identity(c,authorization);p,m,tm=t["projects"],t["project_memberships"],t["tenant_memberships"]
            stmt=select(p.c.id,p.c.name,p.c.slug,m.c.role).select_from(p.join(m,m.c.project_id==p.c.id)
                .join(tm,(tm.c.tenant_id==m.c.tenant_id)&(tm.c.user_id==m.c.user_id))).where(m.c.user_id==actor.user_id).order_by(p.c.id)
            return _page(c,stmt,limit,offset)

    @app.get(prefix+"/{project_id}/datasets")
    def datasets(project_id:UUID,authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.connect() as c:
            actor=identity(c,authorization);authorize(c,actor,project_id,Permission.READ)
            d,v,s=t["datasets"],t["dataset_versions"],t["dataset_seals"]
            stmt=select(d.c.id.label("dataset_id"),d.c.name,d.c.domain,v.c.id.label("version_id"),v.c.version,
                v.c.content_sha256,v.c.created_at).select_from(d.join(v,(d.c.id==v.c.dataset_id)&(d.c.project_id==v.c.project_id))
                .join(s,(s.c.version_id==v.c.id)&(s.c.project_id==v.c.project_id))).where(d.c.project_id==project_id).order_by(v.c.created_at.desc(),v.c.id)
            return _page(c,stmt,limit,offset)

    @app.post(prefix+"/{project_id}/datasets",status_code=201)
    def publish(project_id:UUID,body:Publish,request:Request,authorization:Auth=None):
        if len(body.dataset.cases)>200 or len(body.dataset.model_dump_json().encode())>1024*1024:raise ValueError("bounded dataset")
        with engine.begin() as c:
            actor=identity(c,authorization)
            version=registry.publish(c,actor,project_id,body.name,body.dataset,correlation_id=corr(request))
            return {"version_id":version,"sha256":registry.canonical_digest(body.dataset)}

    @app.get(prefix+"/{project_id}/datasets/{version_id}")
    def version(project_id:UUID,version_id:UUID,request:Request,authorization:Auth=None,include_hidden:bool=False):
        with engine.begin() as c:return registry.read_version(c,identity(c,authorization),project_id,version_id,
            correlation_id=corr(request),include_hidden=include_hidden)

    @app.post(prefix+"/{project_id}/datasets/{version_id}/cases/{case_id}/annotations",status_code=201)
    def annotate(project_id:UUID,version_id:UUID,case_id:UUID,body:AnnotationDraft,request:Request,authorization:Auth=None):
        if len(body.model_dump_json().encode())>16384:raise ValueError("bounded annotation")
        with engine.begin() as c:return {"annotation_id":registry.annotate(c,identity(c,authorization),project_id,version_id,case_id,body,correlation_id=corr(request))}

    @app.get(prefix+"/{project_id}/datasets/{version_id}/review-queue")
    def review_queue(project_id:UUID,version_id:UUID,request:Request,authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.begin() as c:
            actor=identity(c,authorization);authorize(c,actor,project_id,Permission.REVIEW)
            registry.read_version(c,actor,project_id,version_id,correlation_id=corr(request),include_hidden=True)
            d,a=t["dataset_cases"],t["human_annotations"]
            count=select(func.count()).where(a.c.project_id==project_id,a.c.case_id==d.c.id).correlate(d).scalar_subquery()
            stmt=select(d.c.id,d.c.case_key,d.c.split,count.label("annotation_count")).where(d.c.project_id==project_id,
                d.c.dataset_version_id==version_id).order_by(d.c.case_key)
            return _page(c,stmt,limit,offset)

    @app.get(prefix+"/{project_id}/experiments")
    def experiments(project_id:UUID,authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.connect() as c:
            authorize(c,identity(c,authorization),project_id,Permission.READ)
            e=t["experiments"]
            return _page(c,select(e.c.id,e.c.name,e.c.dataset_version_id,e.c.created_at,
                e.c.specification["profile"].astext.label("profile")).where(e.c.project_id==project_id).order_by(e.c.created_at.desc(),e.c.id),limit,offset)

    @app.get(prefix+"/{project_id}/profiles")
    def profiles(project_id:UUID,authorization:Auth=None):
        with engine.connect() as c:authorize(c,identity(c,authorization),project_id,Permission.READ)
        return {"profiles":[{"key":profile.ADAPTER,"mode":"FIXTURE","budget_usd":"0","synthetic":True,
            "supported_cases":[{"case_key":k,"prompt":v["prompt"]} for k,v in profile.FIXTURES.items()]}]}

    @app.post(prefix+"/{project_id}/experiments",status_code=201)
    def create_experiment(project_id:UUID,body:Experiment,request:Request,idempotency_key:Key,authorization:Auth=None):
        with engine.begin() as c:return profile.create_experiment(c,identity(c,authorization),project_id,
            body.dataset_version_id,body.name,body.seed,idempotency_key,settings.lock_hash,corr(request))

    @app.post(prefix+"/{project_id}/runs",status_code=202)
    def submit(project_id:UUID,body:Submit,request:Request,response:Response,idempotency_key:Key,authorization:Auth=None):
        with engine.begin() as c:row=profile.submit(c,identity(c,authorization),project_id,
            body.experiment_id,idempotency_key,settings.lock_hash,corr(request))
        # Publish after commit; the durable READY row remains if Redis is down.
        if row["status"]=="QUEUED":settings.wakeups.publish(row["run_id"])
        response.headers["Location"]=f"{prefix}/{project_id}/runs/{row['run_id']}"
        return row|{"mode":"FIXTURE","provider_invocation":"NOT_APPLICABLE"}

    @app.get(prefix+"/{project_id}/runs")
    def runs(project_id:UUID,authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.connect() as c:
            access=authorize(c,identity(c,authorization),project_id,Permission.READ)
            r=t["runs"];stmt=select(r.c.id.label("run_id"),r.c.experiment_id,r.c.status,r.c.mode,r.c.revision,r.c.created_at).where(r.c.project_id==project_id)
            return _page(c,_visible(access,stmt,r).order_by(r.c.created_at.desc(),r.c.id),limit,offset)

    @app.get(prefix+"/{project_id}/runs/{run_id}")
    def run(project_id:UUID,run_id:UUID,authorization:Auth=None):
        with engine.connect() as c:
            row=_run(c,identity(c,authorization),project_id,run_id)
            q,j=t["run_requests"],t["run_jobs"]
            expected=c.scalar(select(q.c.expected_cases).where(q.c.project_id==project_id,q.c.run_id==run_id))
            job=c.execute(select(j.c.status,j.c.attempt,j.c.max_attempts,j.c.last_error).where(j.c.project_id==project_id,j.c.run_id==run_id)).mappings().one_or_none()
            return {"run_id":run_id,"status":row["status"],"mode":row["mode"],"revision":row["revision"],
                "expected_cases":expected,"dataset_version_id":row["dataset_version_id"],
                "job":dict(job) if job else None}

    @app.post(prefix+"/{project_id}/runs/{run_id}/cancel")
    def cancel(project_id:UUID,run_id:UUID,body:Cancel,authorization:Auth=None):
        with engine.begin() as c:
            actor=identity(c,authorization);_run(c,actor,project_id,run_id)
            return jobs.cancel(c,actor,project_id,run_id,body.expected_revision)

    @app.get(prefix+"/{project_id}/runs/{run_id}/cases")
    def cases(project_id:UUID,run_id:UUID,authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.connect() as c:
            _run(c,identity(c,authorization),project_id,run_id)
            ce,d=t["case_executions"],t["dataset_cases"]
            stmt=select(ce.c.id,ce.c.case_id,d.c.case_key,ce.c.execution_status,ce.c.evaluation_status,ce.c.oracle_verdict,ce.c.retry_count).select_from(
                ce.join(d,(d.c.id==ce.c.case_id)&(d.c.project_id==ce.c.project_id))).where(ce.c.project_id==project_id,ce.c.run_id==run_id).order_by(d.c.case_key)
            return _page(c,stmt,limit,offset)

    @app.get(prefix+"/{project_id}/cases/{case_id}")
    def case(project_id:UUID,case_id:UUID,request:Request,authorization:Auth=None):
        with engine.begin() as c:
            actor=identity(c,authorization);r=_case(c,actor,project_id,case_id)
            e,i=t["evidence_objects"],t["trace_identity"]
            evidence=c.execute(select(e.c.id,e.c.content_sha256,e.c.media_type,e.c.grade).where(e.c.project_id==project_id,e.c.case_execution_id==case_id).order_by(e.c.id)).mappings().all()
            correlations=c.execute(select(i.c.correlation_id).where(i.c.project_id==project_id,i.c.case_execution_id==case_id).distinct()).scalars().all()
            registry._audit(c,actor,project_id,"WORKBENCH_CASE_READ",corr(request),{"case_execution_id":str(case_id)})
            # Raw prompts and outputs are not returned in generic case detail.
            return {"id":case_id,"run_id":r["run_id"],"execution_status":r["execution_status"],"evaluation_status":r["evaluation_status"],
                "oracle_verdict":r["oracle_verdict"],"retry_count":r["retry_count"],"latency_ms":r["record"].get("latency_ms"),
                "missing_evidence":r["record"].get("missing_evidence",[]),"evidence":[dict(x) for x in evidence],"correlation_ids":correlations}

    @app.get(prefix+"/{project_id}/cases/{case_id}/traces/{correlation_id}")
    def trace(project_id:UUID,case_id:UUID,correlation_id:UUID,authorization:Auth=None):
        with engine.begin() as c:return traces.read(c,identity(c,authorization),project_id,case_id,correlation_id)

    @app.get(prefix+"/{project_id}/artifacts/{evidence_id}")
    def artifact(project_id:UUID,evidence_id:UUID,request:Request,authorization:Auth=None):
        with engine.begin() as c:data=artifacts.read(c,identity(c,authorization),project_id,evidence_id,settings.store,correlation_id=corr(request))
        return Response(data,media_type="application/octet-stream",headers={"Content-Disposition":"attachment; filename="+str(evidence_id)+".bin","X-Content-SHA256":sha256(data).hexdigest()})

    @app.get(prefix+"/{project_id}/runs/{run_id}/evidence-index")
    def evidence_index(project_id:UUID,run_id:UUID,request:Request,authorization:Auth=None):
        with engine.begin() as c:data,digest=artifacts.export_index(c,identity(c,authorization),project_id,run_id,settings.store,correlation_id=corr(request))
        return Response(data,media_type="application/x-ndjson",headers={"Content-Disposition":"attachment; filename=evidence-index.jsonl","X-Content-SHA256":digest})

    @app.get(prefix+"/{project_id}/runs/{run_id}/metrics")
    def metrics(project_id:UUID,run_id:UUID,authorization:Auth=None):
        with engine.connect() as c:
            row=_run(c,identity(c,authorization),project_id,run_id)
            ce,q=t["case_executions"],t["run_requests"]
            expected=c.scalar(select(q.c.expected_cases).where(q.c.project_id==project_id,q.c.run_id==run_id))
            stmt=select(ce.c.execution_status,ce.c.evaluation_status,ce.c.oracle_verdict,func.count().label("count")).where(
                ce.c.project_id==project_id,ce.c.run_id==run_id).group_by(ce.c.execution_status,ce.c.evaluation_status,ce.c.oracle_verdict)
            counts=[dict(r) for r in c.execute(stmt).mappings()]
            total=sum(x["count"] for x in counts);assessed=sum(x["count"] for x in counts if x["evaluation_status"]=="ASSESSED")
            passed=sum(x["count"] for x in counts if x["oracle_verdict"]=="PASS")
            failed=sum(x["count"] for x in counts if x["oracle_verdict"]=="FAIL")
            return {"run_id":run_id,"mode":row["mode"],"expected":expected,"recorded":total,"assessed":assessed,
                "passed":passed,"failed":failed,"unassessed":total-assessed,
                "behavioral_pass_rate":passed/assessed if assessed else None,
                "assessment_coverage":assessed/expected if expected else None,"counts":counts,
                "cost_usd":"0" if row["mode"]=="FIXTURE" else None,
                "release_eligible":False,"scope":"DURABLE_CASE_COUNTS_NOT_EVALUATOR_ADEQUACY"}

    @app.get(prefix+"/{project_id}/audit")
    def audit(project_id:UUID,authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.connect() as c:
            authorize(c,identity(c,authorization),project_id,Permission.REVIEW)
            a=t["audit_events"]
            return _page(c,select(a.c.id,a.c.action,a.c.correlation_id,a.c.created_at).where(a.c.project_id==project_id)
                .order_by(a.c.created_at.desc(),a.c.id),limit,offset)

    from tracefault.api.investigation_routes import register as register_investigations
    register_investigations(app,engine,identity,settings)
