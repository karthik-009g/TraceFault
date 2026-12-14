"""Bounded workbench fixture profile. Not a domain model or live provider.

The fixture mapping is server-owned and never derived from accepted outputs.
Execution is durable through the existing fenced worker, case/trace/artifact
registries and PostgreSQL lifecycle. No user-defined code or URL execution.
"""
from datetime import datetime,timezone
from hashlib import sha256
import json
from uuid import UUID,uuid4,uuid5
from sqlalchemy import select
from tracefault.auth.rbac import authorize,Permission,AuthorizationError
from tracefault.db.models import tables as t
from tracefault.datasets.registry import read_version,_audit
from tracefault.execution import jobs,lifecycle
from tracefault.core.contracts import RunManifest,CaseRecord,PROVENANCE_BY_MODE
from tracefault.sut.adapters import FixtureAdapter
from tracefault.sut.runner import execute
from tracefault.sut.contracts import Request
from tracefault.traces.capture import Capture
from tracefault.traces.registry import persist
from tracefault.artifacts.registry import attach
from tracefault.artifacts.store import FileStore

ADAPTER="workbench-fixture"
VERSION="v1"
EVALUATOR="workbench-exact-fixture"
FIXTURES={"sentinel-3":{"prompt":"Return the synthetic sentinel three.","output":{"value":3}},
          "sentinel-7":{"prompt":"Return the synthetic sentinel seven.","output":{"value":7}}}
def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
def digest(value):return sha256(canonical(value)).hexdigest()
FIXTURE_SHA=digest(FIXTURES)
ORACLE=digest("exact canonical JSON equality to independently supplied accepted outputs v1")

def identity(project,kind,key):
    return uuid5(project,kind+":"+key)

def key_ok(key):
    if type(key) is not str or not 1<=len(key)<=128 or key!=key.strip() or not key.isascii() or any(not (c.isalnum() or c in "._-") for c in key):
        raise ValueError("invalid idempotency key")

def _one(conn,table,project,ident):
    q=t[table]
    row=conn.execute(select(q).where(q.c.project_id==project,q.c.id==ident)).mappings().one_or_none()
    if row is None:raise LookupError("scoped resource unavailable")
    return row

def _ensure(conn,table,project,ident,**values):
    q=t[table]
    row=conn.execute(select(q).where(q.c.project_id==project,q.c.id==ident)).mappings().one_or_none()
    if row is None:conn.execute(q.insert().values(id=ident,project_id=project,**values))
    elif any(row[k]!=v for k,v in values.items()):raise lifecycle.LifecycleConflict("registered profile drift")
    return ident

def _validate_cases(dataset):
    if dataset["domain"]!="SQL":raise ValueError("fixture demonstration domain must be SQL")
    rows=[x for x in dataset["cases"] if x["definition"]["split"]=="DEVELOPMENT"]
    if not 1<=len(rows)<=len(FIXTURES):raise ValueError("unsupported fixture cases")
    for row in rows:
        d=row["definition"];f=FIXTURES.get(d["case_key"])
        if f is None or d["prompt"]!=f["prompt"]:raise ValueError("unsupported fixture prompt")
    return rows

def create_experiment(conn,actor,project,dataset_version,name,seed,key,lock_hash,correlation):
    authorize(conn,actor,project,Permission.EXECUTE)
    key_ok(key)
    if type(seed) is not int or not -(2**31)<=seed<2**31:raise ValueError("bounded seed")
    if type(name) is not str or not 1<=len(name.strip())<=120:raise ValueError("bounded experiment name")
    p=t["projects"]
    conn.execute(select(p.c.id).where(p.c.id==project).with_for_update()).one()
    dataset=read_version(conn,actor,project,dataset_version,correlation_id=correlation)
    _validate_cases(dataset)
    ident=identity(project,"experiment",key)
    expected={"profile":ADAPTER,"fixture_sha256":FIXTURE_SHA,"dataset_version_id":str(dataset_version),
              "dataset_sha256":dataset["sha256"],"seed":seed,"budget_usd":"0",
              "split":"DEVELOPMENT","python_lock_hash":lock_hash,"requester":str(actor.user_id)}
    e=t["experiments"]
    old=conn.execute(select(e).where(e.c.project_id==project,e.c.id==ident)).mappings().one_or_none()
    if old:
        if old["name"]!=name.strip() or any(old["specification"].get(k)!=v for k,v in expected.items()):
            raise lifecycle.LifecycleConflict("experiment idempotency conflict")
        return {"experiment_id":ident,"profile":ADAPTER,"replayed":True}
    adapter=_ensure(conn,"sut_adapters",project,identity(project,"adapter",ADAPTER),
                    adapter_key=ADAPTER,capabilities={"mode":"FIXTURE","synthetic":True})
    sut=_ensure(conn,"sut_versions",project,identity(project,"sut",ADAPTER+"-"+VERSION),
                adapter_id=adapter,version=VERSION,configuration={"fixture_sha256":FIXTURE_SHA})
    policy=_ensure(conn,"evaluation_policies",project,identity(project,"policy",ORACLE),
                   name=EVALUATOR,policy_sha256=ORACLE,rules={"exact_json":True,"synthetic":True})
    evaluator=_ensure(conn,"evaluators",project,identity(project,"evaluator",EVALUATOR),evaluator_key=EVALUATOR,kind="ORACLE")
    _ensure(conn,"evaluator_versions",project,identity(project,"evaluator-version",ORACLE),
            evaluator_id=evaluator,version_sha256=ORACLE,specification={"exact_json":True})
    now=datetime.now(timezone.utc).isoformat()
    from tracefault.core.contracts import EnvironmentSnapshot
    env=EnvironmentSnapshot.model_validate({"clock_utc":now,"role":"synthetic-fixture-host","snapshot_hash":FIXTURE_SHA})
    env_json=env.model_dump(mode="json")
    env_id=_ensure(conn,"environment_snapshots",project,identity(project,"environment",str(ident)),
                   snapshot_sha256=digest(env_json),manifest=env_json)
    spec=expected|{"sut_version_id":str(sut),"environment_id":str(env_id),"created_at":now}
    conn.execute(e.insert().values(id=ident,project_id=project,dataset_version_id=dataset_version,
        policy_id=policy,name=name.strip(),specification=spec))
    _audit(conn,actor,project,"WORKBENCH_EXPERIMENT_CREATED",correlation,{"experiment_id":str(ident),"profile":ADAPTER})
    return {"experiment_id":ident,"profile":ADAPTER,"replayed":False}

def submit(conn,actor,project,experiment_id,key,lock_hash,correlation):
    authorize(conn,actor,project,Permission.EXECUTE)
    key_ok(key)
    exp=_one(conn,"experiments",project,experiment_id);spec=exp["specification"]
    if spec.get("profile")!=ADAPTER or spec.get("fixture_sha256")!=FIXTURE_SHA or spec.get("python_lock_hash")!=lock_hash:
        raise lifecycle.LifecycleConflict("unsupported or drifted execution profile")
    if spec["requester"]!=str(actor.user_id):raise AuthorizationError("experiment owner required")
    env_id=UUID(spec["environment_id"]);env=_one(conn,"environment_snapshots",project,env_id)
    m=RunManifest.model_validate({"run_id":str(identity(project,"run",key)),"purpose":"SUT_CAPABILITY",
        "execution_mode":"FIXTURE","project_id":str(project),"sut":{"adapter":ADAPTER,"version":VERSION},
        "evaluator_versions":{EVALUATOR:ORACLE},"dataset":{"id":str(exp["dataset_version_id"]),
        "sha256":spec["dataset_sha256"],"split":"DEVELOPMENT"},"environment":env["manifest"],
        "runtime":{"python_lock_hash":lock_hash,"container_digests":[],"seed":spec["seed"],"budget_usd":"0"},
        "integrity":{"artifact_index_sha256":sha256(b"").hexdigest(),"created_at_utc":spec["created_at"]},
        "missing_evidence":[{"field":"artifact_index_sha256","reason":"pre-execution; verified index exported after persistence"}]})
    row=lifecycle.schedule(conn,actor,project,m,experiment_id=experiment_id,environment_id=env_id,
        sut_version_id=UUID(spec["sut_version_id"]),idempotency_key=key,correlation_id=correlation)
    if row["status"]=="CREATED":
        lifecycle.transition(conn,actor,project,m.run_id,"VALIDATING",expected_revision=row["revision"],
            correlation_id=correlation,reason="validated synthetic fixture profile")
        jobs.enqueue(conn,actor,project,m.run_id,expected_revision=row["revision"]+1,
                     correlation_id=correlation,max_attempts=3)
        row=lifecycle._result(lifecycle._managed(conn,project,m.run_id))
    return row

def handle(engine,lease,store:FileStore):
    # All writes are fenced, atomic and bounded to two static fixture cases.
    with engine.begin() as c:
        _,row,actor=jobs._fence(c,lease)
        m=RunManifest.model_validate(row["manifest"])
        if row["status"]!="QUEUED" or m.execution_mode not in {"FIXTURE","COUNTERFACTUAL_REPLAY"} or (m.sut.adapter,m.sut.version)!=(ADAPTER,VERSION):
            raise ValueError("unsupported workbench job")
        if m.environment.snapshot_hash!=FIXTURE_SHA or m.runtime.provider is not None or m.runtime.budget_usd!=0:
            raise ValueError("fixture manifest drift")
        dataset=read_version(c,actor,lease.project_id,UUID(m.dataset.id),correlation_id=str(lease.run_id))
        rows=_validate_cases(dataset)
        if dataset["sha256"]!=m.dataset.sha256 or len(rows)!=row["expected_cases"]:raise ValueError("dataset drift")
        jobs.advance(c,lease,"PREPARING_ENV");jobs.advance(c,lease,"RUNNING")
        if m.execution_mode=="COUNTERFACTUAL_REPLAY":
            from tracefault.api.investigations import replay_adapter
            adapter=replay_adapter(c,actor,lease.project_id,m,store,str(lease.run_id))
        else:adapter=FixtureAdapter(ADAPTER,VERSION,{k:v["output"] for k,v in FIXTURES.items()})
        captured=[]
        try:
            for case in rows:
                d=case["definition"];cap=Capture(lease.project_id,lease.run_id,case["id"])
                captured.append(cap)
                result=execute(adapter,m,Request(dataset_case_id=case["id"],case_key=d["case_key"],prompt=d["prompt"]),cap)
                if result.status!="COMPLETED" or result.observation is None:raise ValueError("fixture invocation incomplete")
                # The oracle consumes the observation and independently supplied
                # expected labels, never a generated output derived from labels.
                output=result.observation.output
                verdict="PASS" if any(canonical(output)==canonical(v) for v in d["accepted_outputs"]) else "FAIL"
                data=canonical({"output":output});eid=uuid4()
                record=CaseRecord.model_validate({"run_id":str(lease.run_id),"case_id":d["case_key"],
                    "execution_mode":m.execution_mode.value,"execution_provenance":PROVENANCE_BY_MODE[m.execution_mode].value,
                    "source_run_id":str(m.source_run_id) if m.source_run_id else None,
                    "execution_status":"COMPLETED","evaluation_status":"ASSESSED","oracle_verdict":verdict,
                    "request_processed":True,"original_prompt":d["prompt"],"expected_semantics":d["expected_semantics"],
                    "accepted_outputs":d["accepted_outputs"],"refusal_conditions":d["refusal_conditions"],
                    "slice_tags":d["slice_tags"],"split":d["split"],"retry_count":lease.attempt-1,
                    "latency_ms":str(result.latency_ns/1_000_000),"raw_output":output,
                    "evidence":[{"evidence_id":str(eid),"sha256":sha256(data).hexdigest(),"grade":"OBSERVED","media_type":"application/json"}],
                    "oracle_observations":[{"evaluator_id":EVALUATOR,"evaluator_version":ORACLE,"status":"ASSESSED",
                        "verdict":verdict,"evidence_ids":[str(eid)],"denominator_basis":"one observed synthetic fixture case"}]})
                captured[-1]=(cap,record,eid,data)
            jobs.advance(c,lease,"ASSESSING");jobs.advance(c,lease,"PERSISTING")
            for cap,record,eid,data in captured:
                ce=jobs.record(c,lease,record)
                attach(c,actor,lease.project_id,eid,store,len(data),[data],correlation_id=str(cap.correlation_id))
                persist(c,actor,lease.project_id,ce,cap,store)
            jobs.finish(c,lease)
        finally:
            for item in captured:
                (item[0] if isinstance(item,tuple) else item).close()
