"""Synthetic-only G1 startup profile, not a production deployment or a domain lab."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import sys
import time
from uuid import UUID,uuid4,uuid5
import jwt
from redis import Redis
from sqlalchemy import select,text
from sqlalchemy.engine import make_url
from tracefault.api.app import create_app
from tracefault.auth.jwt_auth import JWTConfig
from tracefault.auth.rbac import principal_for_subject
from tracefault.core.contracts import RunManifest,CaseRecord
from tracefault.datasets.contracts import DatasetDraft
from tracefault.datasets.registry import publish,canonical_digest
from tracefault.db.migrate import migrate
from tracefault.db.models import tables as t
from tracefault.db.session import make_engine
from tracefault.execution import jobs,lifecycle
from tracefault.artifacts.store import FileStore
from tracefault.artifacts.registry import attach,export_index
from tracefault.sut.adapters import FixtureAdapter
from tracefault.sut.contracts import Request
from tracefault.sut.runner import execute
from tracefault.traces.capture import Capture
from tracefault.traces.registry import persist

NS=UUID("5ff33049-8206-41b5-aa0f-fd1639db060d")
def ident(name): return uuid5(NS,name)
PROJECT=ident("synthetic-project")
TENANT=ident("synthetic-tenant")
ACTOR=ident("synthetic-operator")
RUN=ident("foundation-smoke-v1")
SUBJECT="tracefault-demo-operator"
ORACLE=sha256(b"TF018 bootstrap smoke oracle: compare observed output to frozen accepted outputs v1").hexdigest()
HEARTBEAT=Path("/tmp/tracefault-worker-heartbeat")
DRAFT=DatasetDraft.model_validate({"version":"v1","domain":"SQL","source":"synthetic startup check only","license":"CC0","cases":[{"case_key":"smoke","split":"DEVELOPMENT","group_key":"startup","prompt":"Return the synthetic startup sentinel.","expected_semantics":{"value":3},"accepted_outputs":[{"value":3}],"refusal_conditions":[],"source_refs":["TF018 synthetic startup fixture"]}]})

def settings():
    if os.environ.get("TRACEFAULT_PROFILE")!="synthetic": raise ValueError("only synthetic profile supported")
    url=os.environ["TRACEFAULT_DATABASE_URL"]
    parsed=make_url(url)
    if parsed.database!="tracefault_demo" or parsed.get_backend_name()!="postgresql": raise ValueError("dedicated synthetic database required")
    key=os.environ["TRACEFAULT_JWT_KEY"]
    if not re.fullmatch(r"[0-9a-f]{64}",key): raise ValueError("generated JWT key required")
    return url,os.environ["TRACEFAULT_REDIS_URL"],JWTConfig(bytes.fromhex(key),"tracefault-local","tracefault-local"),Path(os.environ["TRACEFAULT_ARTIFACT_ROOT"])

def connect(url):
    # Bound dependency failures in health probes and worker reconnects.
    engine=make_engine(url)
    return engine

def checks(engine,redis,root,worker=False):
    result={}
    try:
        with engine.connect() as c:
            revision=c.scalar(text("select version_num from alembic_version"))
            database=c.scalar(text("select current_database()"))
            result["postgresql"]=revision=="0008" and database=="tracefault_demo"
            result["synthetic_seed"]=bool(c.scalar(select(t["projects"].c.id).where(t["projects"].c.id==PROJECT)))
    except Exception:
        result["postgresql"]=False;result["synthetic_seed"]=False
    try: result["redis"]=redis.ping() is True
    except Exception: result["redis"]=False
    try:
        store=FileStore(root)
        marker=uuid4()
        data=b"tracefault-doctor";digest=sha256(data).hexdigest()
        store.put(marker,digest,len(data),[data])
        result["artifacts"]=store.read(marker,digest,len(data))==data
        path=store._path(marker,digest);path.unlink();path.parent.rmdir()
    except Exception: result["artifacts"]=False
    if worker:
        try: result["worker"]=time.time()-HEARTBEAT.stat().st_mtime<20
        except OSError: result["worker"]=False
    return {"ready":all(result.values()),"profile":"synthetic","checks":result}

def add(conn,table_name,key,**values):
    v=ident(key)
    conn.execute(t[table_name].insert().values(id=v,project_id=PROJECT,**values))
    return v

def bootstrap(url,engine,root):
    FileStore(root)
    migrate(url,"0008")
    with engine.begin() as c:
        c.execute(text("select pg_advisory_xact_lock(182018)"))
        if c.scalar(select(t["projects"].c.id).where(t["projects"].c.id==PROJECT)):
            if c.scalar(select(t["runs"].c.id).where(t["runs"].c.id==RUN))!=RUN:
                raise ValueError("incomplete synthetic seed")
            return
        c.execute(t["projects"].insert().values(id=PROJECT,name="Synthetic foundation smoke",slug="synthetic-foundation"))
        c.execute(t["tenants"].insert().values(id=TENANT,name="Synthetic tenant"))
        c.execute(t["users"].insert().values(id=ACTOR,subject=SUBJECT))
        c.execute(t["project_tenants"].insert().values(project_id=PROJECT,tenant_id=TENANT))
        c.execute(t["tenant_memberships"].insert().values(tenant_id=TENANT,user_id=ACTOR,role="MEMBER"))
        c.execute(t["project_memberships"].insert().values(project_id=PROJECT,tenant_id=TENANT,user_id=ACTOR,role="ADMIN"))
        actor=principal_for_subject(c,SUBJECT)
        dv=publish(c,actor,PROJECT,"foundation-smoke",DRAFT,correlation_id="synthetic-bootstrap")
        adapter=add(c,"sut_adapters","adapter",adapter_key="synthetic-startup",capabilities={"mode":"FIXTURE"})
        sut=add(c,"sut_versions","sut",adapter_id=adapter,version="v1",configuration={"synthetic":True})
        policy=add(c,"evaluation_policies","policy",name="startup-only",policy_sha256=ORACLE,rules={"synthetic":True})
        ev=add(c,"evaluators","oracle",evaluator_key="bootstrap-equality",kind="ORACLE")
        add(c,"evaluator_versions","oracle-v1",evaluator_id=ev,version_sha256=ORACLE,specification={"comparison":"exact accepted output","synthetic":True})
        exp=add(c,"experiments","experiment",dataset_version_id=dv,policy_id=policy,name="startup smoke",specification={})
        now=datetime.now(timezone.utc).isoformat()
        lock_hash=sha256(Path(os.environ["TRACEFAULT_LOCK_FILE"]).read_bytes()).hexdigest()
        manifest=RunManifest.model_validate({"run_id":str(RUN),"purpose":"SUT_CAPABILITY","execution_mode":"FIXTURE","project_id":str(PROJECT),
            "sut":{"adapter":"synthetic-startup","version":"v1"},"evaluator_versions":{"bootstrap-equality":ORACLE},
            "dataset":{"id":str(dv),"sha256":canonical_digest(DRAFT),"split":"DEVELOPMENT"},
            "environment":{"clock_utc":now,"role":"synthetic-operator"},
            "runtime":{"python_lock_hash":lock_hash,"container_digests":[],"seed":18,"budget_usd":"0"},
            "integrity":{"artifact_index_sha256":sha256(b"").hexdigest(),"created_at_utc":now},
            "missing_evidence":[{"field":"artifact_index_sha256","reason":"startup pre-execution placeholder; actual index exported after persistence"}]})
        env=add(c,"environment_snapshots","environment",snapshot_sha256=sha256(manifest.environment.model_dump_json().encode()).hexdigest(),manifest=manifest.environment.model_dump(mode="json"))
        jobs.configure_pool(c,"reference",1)
        lifecycle.schedule(c,actor,PROJECT,manifest,experiment_id=exp,environment_id=env,sut_version_id=sut,idempotency_key="startup-v1",correlation_id="synthetic-bootstrap")
        lifecycle.transition(c,actor,PROJECT,RUN,"VALIDATING",expected_revision=0,correlation_id="synthetic-bootstrap",reason="synthetic startup")
        jobs.enqueue(c,actor,PROJECT,RUN,expected_revision=1,correlation_id="synthetic-bootstrap",max_attempts=3)

def handle_smoke(engine,lease,root):
    if lease.run_id!=RUN or lease.project_id!=PROJECT:
        raise ValueError("synthetic worker accepts only bootstrap smoke run")
    store=FileStore(root)
    # Tiny local fixture: transitions, evidence index, trace, assessment and
    # finalization are committed together. A crash rolls back the whole unit.
    with engine.begin() as c:
        _,row,actor=jobs._fence(c,lease)
        m=RunManifest.model_validate(row["manifest"])
        if row["status"]!="QUEUED" or m.execution_mode!="FIXTURE": raise ValueError("unexpected startup state")
        case=c.execute(select(t["dataset_cases"]).where(t["dataset_cases"].c.dataset_version_id==row["dataset_version_id"],t["dataset_cases"].c.case_key=="smoke")).mappings().one()
        d=case["definition"]
        jobs.advance(c,lease,"PREPARING_ENV");jobs.advance(c,lease,"RUNNING")
        cap=Capture(PROJECT,RUN,case["id"])
        try:
            observed=execute(FixtureAdapter("synthetic-startup","v1",{"smoke":{"value":3}}),m,Request(dataset_case_id=case["id"],case_key=d["case_key"],prompt=d["prompt"]),cap)
            jobs.advance(c,lease,"ASSESSING")
            if observed.status!="COMPLETED" or observed.observation is None: raise ValueError("startup fixture incomplete")
            output=observed.observation.output
            verdict="PASS" if output in d["accepted_outputs"] else "FAIL"
            data=json.dumps({"output":output},sort_keys=True,separators=(",",":")).encode()
            eid=ident("startup-evidence")
            record=CaseRecord.model_validate({"run_id":str(RUN),"case_id":d["case_key"],"execution_mode":"FIXTURE","execution_provenance":"SYNTHETIC_FIXTURE",
                "execution_status":"COMPLETED","evaluation_status":"ASSESSED","oracle_verdict":verdict,"request_processed":True,
                "original_prompt":d["prompt"],"expected_semantics":d["expected_semantics"],"accepted_outputs":d["accepted_outputs"],
                "refusal_conditions":d["refusal_conditions"],"slice_tags":d["slice_tags"],"split":d["split"],"retry_count":0,
                "raw_output":output,"evidence":[{"evidence_id":str(eid),"sha256":sha256(data).hexdigest(),"grade":"OBSERVED","media_type":"application/json"}],
                "oracle_observations":[{"evaluator_id":"bootstrap-equality","evaluator_version":ORACLE,"status":"ASSESSED","verdict":verdict,"evidence_ids":[str(eid)],"denominator_basis":"single synthetic startup case"}]})
            jobs.advance(c,lease,"PERSISTING")
            ce=jobs.record(c,lease,record)
            attach(c,actor,PROJECT,eid,store,len(data),[data],correlation_id=str(cap.correlation_id))
            persist(c,actor,PROJECT,ce,cap,store)
            jobs.finish(c,lease)
        finally: cap.close()

def demo_status(engine,root):
    with engine.begin() as c:
        r=c.execute(select(t["runs"].c.status,t["runs"].c.mode).where(t["runs"].c.id==RUN)).one()
        j=c.execute(select(t["run_jobs"].c.status,t["run_jobs"].c.attempt).where(t["run_jobs"].c.run_id==RUN)).one()
        cases=c.execute(select(t["case_executions"]).where(t["case_executions"].c.run_id==RUN)).mappings().all()
        result={"run_status":r.status,"mode":r.mode,"job_status":j.status,"attempts":j.attempt,"cases":len(cases),"verified_artifacts":0}
        if r.status=="COMPLETED" and len(cases)==1:
            actor=principal_for_subject(c,SUBJECT)
            data,digest=export_index(c,actor,PROJECT,RUN,FileStore(root),correlation_id="startup-status")
            result.update(verified_artifacts=json.loads(data.splitlines()[0])["count"],actual_index_sha256=digest,
                verdict=cases[0]["oracle_verdict"],provenance=cases[0]["record"]["execution_provenance"])
        return result

def token(config):
    now=int(time.time())
    return jwt.encode({"iss":config.issuer,"aud":config.audience,"sub":SUBJECT,"iat":now,"nbf":now,"exp":now+120},config.key,algorithm="HS256")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["bootstrap","doctor","api","worker","status","demo-token"])
    parser.add_argument("--worker",action="store_true")
    args=parser.parse_args()
    url,redis_url,config,root=settings()
    engine=connect(url);redis=Redis.from_url(redis_url,socket_timeout=2,socket_connect_timeout=2)
    try:
        if args.command=="bootstrap":
            bootstrap(url,engine,root);print("synthetic_bootstrap_complete")
        elif args.command=="doctor":
            result=checks(engine,redis,root,args.worker);print(json.dumps(result,sort_keys=True));return 0 if result["ready"] else 1
        elif args.command=="status":
            print(json.dumps(demo_status(engine,root),sort_keys=True))
        elif args.command=="demo-token": print(token(config))
        elif args.command=="api":
            from fastapi.responses import JSONResponse
            import uvicorn
            from tracefault.api.workbench import Settings
            app=create_app(engine,config,workbench=Settings(FileStore(root),jobs.RedisWakeups(redis),sha256(Path(os.environ['TRACEFAULT_LOCK_FILE']).read_bytes()).hexdigest()))
            if os.environ.get("TRACEFAULT_WORKBENCH_ROOT"):
                from tracefault.api.static import mount_workbench
                mount_workbench(app,os.environ["TRACEFAULT_WORKBENCH_ROOT"])
            @app.get("/health")
            def health(): return {"status":"alive","profile":"synthetic"}
            @app.get("/ready")
            def ready():
                result=checks(engine,redis,root)
                return JSONResponse(result,status_code=200 if result["ready"] else 503)
            uvicorn.run(app,host="0.0.0.0",port=8000,access_log=False)
        elif args.command=="worker":
            stopped=False
            def stop(*_):
                nonlocal stopped
                stopped=True
            signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
            from tracefault.api.fixture_profile import handle as handle_fixture
            def dispatch(e,l):
                if l.run_id==RUN and l.project_id==PROJECT:return handle_smoke(e,l,root)
                return handle_fixture(e,l,FileStore(root))
            worker=jobs.Worker(engine,jobs.RedisWakeups(redis),"synthetic-"+uuid4().hex,dispatch)
            while not stopped:
                try:
                    worker.tick();HEARTBEAT.touch()
                except Exception:
                    # Never emit raw DB errors, URLs or secrets.
                    print("worker_cycle_failed",file=sys.stderr,flush=True)
                time.sleep(.5)
    finally:
        redis.close();engine.dispose()
    return 0

if __name__=="__main__": sys.exit(main())
