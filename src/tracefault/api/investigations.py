"""Bounded, reviewed counterfactual fixture replays and paired regression.

Only server-registered substitutions are executable. The reviewer authorizes a
frozen plan; the author/operator separately schedules durable jobs. A passing
fixture comparison never authorizes release. No arbitrary code, SQL or network.
"""
from hashlib import sha256
from uuid import UUID
import json
from sqlalchemy import select
from tracefault.auth.rbac import authorize,Permission,AuthorizationError,principal_for_subject
from tracefault.core.contracts import RunManifest,ExperimentMode
from tracefault.api import fixture_profile as p
from tracefault.db.models import tables as t
from tracefault.datasets.registry import _audit
from tracefault.execution import lifecycle,jobs
from tracefault.artifacts.registry import read,export_index
from tracefault.sut.adapters import FixtureAdapter

STAGE="FIXTURE_OUTPUT"
# Predetermined alternatives, not generated from expected labels.
ALTERNATIVES={"sentinel-3":{"candidate":{"value":4},"negative":{"value":5}},
              "sentinel-7":{"candidate":{"value":8},"negative":{"value":9}}}
VARIANTS=("candidate","negative")

class CounterfactualFixture(FixtureAdapter):
    modes=frozenset({ExperimentMode.COUNTERFACTUAL_REPLAY})

def _conflict(message="frozen intervention or evidence changed"):
    raise lifecycle.LifecycleConflict(message)

def _lock(c,project):
    q=t["projects"];c.execute(select(q.c.id).where(q.c.id==project).with_for_update()).one()

def _row(c,table,project,ident):
    return p._one(c,table,project,ident)

def _map(case_key,variant):
    if case_key not in ALTERNATIVES or variant not in VARIANTS:raise ValueError("unregistered intervention")
    values={k:v["output"] for k,v in p.FIXTURES.items()}
    values[case_key]=ALTERNATIVES[case_key][variant]
    return values

def _output(c,actor,project,ce,store,correlation):
    record=ce["record"]
    ev=t["evidence_objects"]
    rows=c.execute(select(ev).where(ev.c.project_id==project,ev.c.case_execution_id==ce["id"])).mappings().all()
    if len(rows)!=1 or record.get("execution_status")!="COMPLETED" or record.get("evaluation_status")!="ASSESSED":_conflict("complete assessed evidence required")
    e=rows[0]
    data=read(c,actor,project,e["id"],store,correlation_id=correlation)
    if data!=p.canonical({"output":record["raw_output"]}) or sha256(data).hexdigest()!=e["content_sha256"]:_conflict()
    if not any(x["evidence_id"]==str(e["id"]) and x["sha256"]==e["content_sha256"] for x in record["evidence"]):_conflict()
    verdict="PASS" if any(p.canonical(record["raw_output"])==p.canonical(x) for x in record["accepted_outputs"]) else "FAIL"
    if verdict!=ce["oracle_verdict"] or verdict!=record["oracle_verdict"]:_conflict()
    return {"case_execution_id":str(ce["id"]),"case_id":str(ce["case_id"]),"case_key":record["case_id"],
            "verdict":verdict,"output_sha256":e["content_sha256"],"evidence_id":str(e["id"]),
            "record_sha256":p.digest(record),"labels_sha256":p.digest(record["accepted_outputs"])}

def _base(c,actor,project,case_id,store,correlation):
    authorize(c,actor,project,Permission.READ)
    ce=_row(c,"case_executions",project,case_id)
    run=_row(c,"runs",project,ce["run_id"])
    m=RunManifest.model_validate(run["manifest"])
    if run["status"]!="COMPLETED" or m.execution_mode!=ExperimentMode.FIXTURE or m.dataset.split!="DEVELOPMENT" or (m.sut.adapter,m.sut.version)!=(p.ADAPTER,p.VERSION) or m.environment.snapshot_hash!=p.FIXTURE_SHA or m.evaluator_versions!={p.EVALUATOR:p.ORACLE}:_conflict("completed local fixture baseline required")
    o=_output(c,actor,project,ce,store,correlation)
    key=o["case_key"]
    if key not in ALTERNATIVES or o["verdict"]!="FAIL" or ce["record"]["raw_output"]!=p.FIXTURES[key]["output"]:_conflict("registered failed fixture case required")
    return ce,run,o

def _approval(c,project,hid):
    a=t["audit_events"]
    rows=c.execute(select(a.c.actor_id,a.c.details).where(a.c.project_id==project,
        a.c.action=="FIXTURE_INTERVENTION_REVIEWED",a.c.details["hypothesis_id"].astext==str(hid))).mappings().all()
    if len(rows)>1:_conflict("ambiguous reviewer decision")
    return dict(rows[0]["details"]) if rows else None

def _hypothesis(c,actor,project,hid):
    authorize(c,actor,project,Permission.READ)
    row=_row(c,"hypotheses",project,hid)
    proposal=row["proposal"]
    if row["stage"]!=STAGE or row["grade"]!="HYPOTHESIS" or proposal.get("schema")!="tf-fixture-hypothesis-v1":_conflict("unsupported hypothesis")
    return row,proposal

def propose(c,actor,project,case_id,store,correlation):
    authorize(c,actor,project,Permission.EXECUTE);_lock(c,project)
    ce,run,o=_base(c,actor,project,case_id,store,correlation)
    hid=p.identity(project,"hypothesis",str(case_id)+":"+str(actor.user_id))
    proposal={"schema":"tf-fixture-hypothesis-v1","author_id":str(actor.user_id),"baseline_run_id":str(run["id"]),
        "baseline_manifest_sha256":p.digest(run["manifest"]),"source":o,"stage":STAGE,
        "fixture_sha256":p.FIXTURE_SHA,"alternatives":{v:{"mapping_sha256":p.digest(_map(o["case_key"],v)),
         "predicted_verdict":"PASS" if v=="candidate" else "FAIL"} for v in VARIANTS},
        "uncertainty":"Synthetic fixture substitution only; mismatch could also indicate a bad label.",
        "scope":"LOCAL_SYNTHETIC_FIXTURE","release_eligible":False}
    p._ensure(c,"hypotheses",project,hid,case_execution_id=case_id,stage=STAGE,grade="HYPOTHESIS",proposal=proposal)
    _audit(c,actor,project,"FIXTURE_HYPOTHESIS_PROPOSED",correlation,{"hypothesis_id":str(hid),"plan_sha256":p.digest(proposal)})
    return {"hypothesis_id":hid,"proposal":proposal,"plan_sha256":p.digest(proposal)}

def review(c,actor,project,hid,plan_sha,approved,correlation):
    authorize(c,actor,project,Permission.REVIEW);_lock(c,project)
    _,proposal=_hypothesis(c,actor,project,hid)
    if proposal["author_id"]==str(actor.user_id):raise AuthorizationError("author cannot review own plan")
    if plan_sha!=p.digest(proposal):_conflict("plan hash mismatch")
    decision={"hypothesis_id":str(hid),"plan_sha256":plan_sha,"reviewer_id":str(actor.user_id),
              "approved":approved}
    prior=_approval(c,project,hid)
    if prior:
        if prior!=decision:_conflict("review decision is immutable")
        return prior
    _audit(c,actor,project,"FIXTURE_INTERVENTION_REVIEWED",correlation,decision)
    return decision

def _validated(c,actor,project,hid,store,correlation):
    row,proposal=_hypothesis(c,actor,project,hid)
    ce,run,o=_base(c,actor,project,row["case_execution_id"],store,correlation)
    if (proposal["source"]!=o or proposal["baseline_manifest_sha256"]!=p.digest(run["manifest"]) or
        proposal["baseline_run_id"]!=str(run["id"]) or proposal["fixture_sha256"]!=p.FIXTURE_SHA or
        any(proposal["alternatives"][v]["mapping_sha256"]!=p.digest(_map(o["case_key"],v)) for v in VARIANTS)):_conflict()
    approval=_approval(c,project,hid)
    if not approval or not approval["approved"] or approval["plan_sha256"]!=p.digest(proposal) or approval["reviewer_id"]==proposal["author_id"]:
        raise AuthorizationError("independent plan approval required")
    u=t["users"]
    subject=c.scalar(select(u.c.subject).where(u.c.id==UUID(approval["reviewer_id"])))
    authorize(c,principal_for_subject(c,subject),project,Permission.REVIEW)
    return proposal,run,approval

def _spec(hid,proposal,approval,variant):
    return {"schema":"tf-fixture-intervention-v1","hypothesis_id":str(hid),"plan_sha256":p.digest(proposal),
            "review":approval,"variant":variant,"stage":STAGE,"source":proposal["source"],
            "mapping_sha256":proposal["alternatives"][variant]["mapping_sha256"],
            "predicted_verdict":proposal["alternatives"][variant]["predicted_verdict"]}

def schedule(c,actor,project,hid,store,lock_hash,correlation):
    authorize(c,actor,project,Permission.EXECUTE);_lock(c,project)
    proposal,run,approval=_validated(c,actor,project,hid,store,correlation)
    if proposal["author_id"]!=str(actor.user_id):raise AuthorizationError("only hypothesis author may schedule")
    if run["manifest"]["runtime"]["python_lock_hash"]!=lock_hash:_conflict("runtime lock changed")
    result={}
    for variant in VARIANTS:
        iid=p.identity(project,"intervention",str(hid)+":"+variant);spec=_spec(hid,proposal,approval,variant)
        p._ensure(c,"interventions",project,iid,hypothesis_id=hid,specification=spec,specification_sha256=p.digest(spec))
        rid=p.identity(project,"replay-run",str(iid));raw=dict(run["manifest"])
        raw.update(run_id=str(rid),purpose="FAULT_LOCALIZATION",execution_mode="COUNTERFACTUAL_REPLAY",
                   source_run_id=str(run["id"]),intervention_id=str(iid))
        m=RunManifest.model_validate(raw)
        state=lifecycle.schedule(c,actor,project,m,experiment_id=run["experiment_id"],environment_id=run["environment_id"],
            sut_version_id=run["sut_version_id"],idempotency_key="replay-"+iid.hex,correlation_id=correlation)
        if state["status"]=="CREATED":
            lifecycle.transition(c,actor,project,rid,"VALIDATING",expected_revision=state["revision"],
                correlation_id=correlation,reason="reviewed fixed stage substitution")
            jobs.enqueue(c,actor,project,rid,expected_revision=state["revision"]+1,correlation_id=correlation,max_attempts=2)
            state=lifecycle._result(lifecycle._managed(c,project,rid))
        p._ensure(c,"replay_runs",project,p.identity(project,"replay-link",str(iid)),intervention_id=iid,baseline_run_id=run["id"],replay_run_id=rid)
        result[variant]=state
    _audit(c,actor,project,"FIXTURE_REPLAY_SCHEDULED",correlation,{"hypothesis_id":str(hid),"run_ids":[str(x["run_id"]) for x in result.values()]})
    return result

def replay_adapter(c,actor,project,m,store,correlation):
    if m.execution_mode!=ExperimentMode.COUNTERFACTUAL_REPLAY or not m.intervention_id:_conflict()
    iid=UUID(m.intervention_id);i=_row(c,"interventions",project,iid);hid=i["hypothesis_id"]
    proposal,run,approval=_validated(c,actor,project,hid,store,correlation)
    spec=i["specification"];variant=spec["variant"]
    if variant not in VARIANTS or spec!=_spec(hid,proposal,approval,variant) or i["specification_sha256"]!=p.digest(spec):_conflict()
    link=_row(c,"replay_runs",project,p.identity(project,"replay-link",str(iid)))
    if link["intervention_id"]!=iid or link["baseline_run_id"]!=run["id"] or link["replay_run_id"]!=m.run_id:_conflict()
    baseline=RunManifest.model_validate(run["manifest"])
    expected=baseline.model_dump(mode="json")
    expected.update(run_id=str(m.run_id),purpose="FAULT_LOCALIZATION",execution_mode="COUNTERFACTUAL_REPLAY",
        source_run_id=str(run["id"]),intervention_id=str(iid))
    if RunManifest.model_validate(expected)!=m or proposal["author_id"]!=str(actor.user_id):_conflict()
    return CounterfactualFixture(p.ADAPTER,p.VERSION,_map(proposal["source"]["case_key"],variant))

def list_hypotheses(c,actor,project,limit,offset):
    authorize(c,actor,project,Permission.READ)
    h=t["hypotheses"];rows=c.execute(select(h).where(h.c.project_id==project,h.c.stage==STAGE).order_by(h.c.created_at.desc(),h.c.id).limit(limit+1).offset(offset)).mappings().all()
    items=[]
    for row in rows[:limit]:
        proposal=row["proposal"]
        if proposal.get("schema")!="tf-fixture-hypothesis-v1":continue
        ce,run,_= _base_metadata(c,project,row["case_execution_id"])
        items.append({"hypothesis_id":row["id"],"plan_sha256":p.digest(proposal),"proposal":proposal,
                      "review":_approval(c,project,row["id"]),"runs":_linked(c,project,row["id"])})
    return {"items":items,"limit":limit,"offset":offset,"has_more":len(rows)>limit}

def _base_metadata(c,project,case_id):
    ce=_row(c,"case_executions",project,case_id);r=_row(c,"runs",project,ce["run_id"])
    if r["manifest"]["dataset"]["split"]!="DEVELOPMENT" or r["mode"]!="FIXTURE":_conflict()
    return ce,r,None

def _linked(c,project,hid):
    r=t["replay_runs"];out={}
    for variant in VARIANTS:
        iid=p.identity(project,"intervention",str(hid)+":"+variant)
        link=c.execute(select(r).where(r.c.project_id==project,r.c.intervention_id==iid)).mappings().one_or_none()
        if link:
            run=_row(c,"runs",project,link["replay_run_id"])
            out[variant]={"run_id":str(run["id"]),"status":run["status"]}
    return out

def _observations(c,actor,project,run,store,correlation):
    if run["status"]!="COMPLETED":_conflict("completed paired runs required")
    q=t["case_executions"]
    rows=c.execute(select(q).where(q.c.project_id==project,q.c.run_id==run["id"])).mappings().all()
    expected=lifecycle._managed(c,project,run["id"],lock=False)["expected_cases"]
    if len(rows)!=expected or not 1<=expected<=2:_conflict("paired coverage mismatch")
    results={str(x["case_id"]):_output(c,actor,project,x,store,correlation) for x in rows}
    if len(results)!=expected:_conflict()
    _,idx=export_index(c,actor,project,run["id"],store,correlation_id=correlation)
    return results,idx

def compare(c,actor,project,hid,store,correlation):
    authorize(c,actor,project,Permission.EXECUTE);_lock(c,project)
    proposal,baseline,approval=_validated(c,actor,project,hid,store,correlation)
    links=_linked(c,project,hid)
    if set(links)!=set(VARIANTS) or any(x["status"]!="COMPLETED" for x in links.values()):_conflict("both replay runs must complete")
    br,bidx=_observations(c,actor,project,baseline,store,correlation)
    records={};indexes={"baseline":bidx};runs={}
    for variant in VARIANTS:
        run=_row(c,"runs",project,UUID(links[variant]["run_id"]))
        replay_adapter(c,actor,project,RunManifest.model_validate(run["manifest"]),store,correlation)
        rows,idx=_observations(c,actor,project,run,store,correlation)
        if rows.keys()!=br.keys():_conflict()
        records[variant]=rows;indexes[variant]=idx;runs[variant]=run
    pairs=[]
    target=proposal["source"]["case_id"]
    for cid,b in sorted(br.items()):
        a,n=records["candidate"][cid],records["negative"][cid]
        if not b["labels_sha256"]==a["labels_sha256"]==n["labels_sha256"]:_conflict()
        if cid!=target and not(b["output_sha256"]==a["output_sha256"]==n["output_sha256"] and b["verdict"]==a["verdict"]==n["verdict"]):_conflict("non-target case changed")
        pairs.append({"case_key":b["case_key"],"target":cid==target,"baseline":b,"candidate":a,"negative":n})
    if target not in br:_conflict()
    focus=next(x for x in pairs if x["target"])
    supported=(focus["baseline"]["verdict"],focus["candidate"]["verdict"],focus["negative"]["verdict"])==("FAIL","PASS","FAIL")
    regressions=sum(x["baseline"]["verdict"]=="PASS" and x["candidate"]["verdict"]!="PASS" for x in pairs)
    cid=p.identity(project,"paired",str(hid))
    gid=p.identity(project,"release-gate",str(hid))
    summary={"schema":"tf-fixture-paired-v1","hypothesis_id":str(hid),"plan_sha256":p.digest(proposal),
             "comparison_id":str(cid),"gate_id":str(gid),"classification":"INTERVENTION_SUPPORTED" if supported else "INCONCLUSIVE",
             "paired_cases":len(pairs),"pairs":pairs,"index_sha256":indexes,"regressions":regressions,
             "candidate_passes":sum(x["candidate"]["verdict"]=="PASS" for x in pairs),
             "uncertainty":proposal["uncertainty"],"scope":"LOCAL_SYNTHETIC_FIXTURE","release_eligible":False}
    p._ensure(c,"paired_comparisons",project,cid,baseline_run_id=baseline["id"],candidate_run_id=runs["candidate"]["id"],summary=summary)
    exp=_row(c,"experiments",project,baseline["experiment_id"])
    criteria={"schema":"tf-local-release-block-v1","fixture_comparison_sha256":p.digest(summary),
              "status":"BLOCKED","release_eligible":False,"blockers":["SYNTHETIC_FIXTURE_ONLY","EXTERNAL_ACCEPTANCE_PENDING"],
              "retention":"NOT_CONFIGURED","redaction":"TRACE_ALLOWLIST_ONLY_RAW_ARTIFACTS_NOT_GENERAL_PII_REDACTED"}
    p._ensure(c,"release_gates",project,gid,comparison_id=cid,policy_id=exp["policy_id"],criteria=criteria)
    _audit(c,actor,project,"FIXTURE_PAIRED_COMPARISON_RECORDED",correlation,{"hypothesis_id":str(hid),"comparison_id":str(cid),"gate_id":str(gid),"classification":summary["classification"]})
    return summary

def gates(c,actor,project,limit,offset):
    authorize(c,actor,project,Permission.READ)
    g,b=t["release_gates"],t["paired_comparisons"]
    rows=c.execute(select(g.c.id,g.c.criteria,b.c.summary,g.c.created_at).select_from(g.join(b,(g.c.comparison_id==b.c.id)&(g.c.project_id==b.c.project_id)))
        .where(g.c.project_id==project,g.c.criteria["schema"].astext=="tf-local-release-block-v1").order_by(g.c.created_at.desc(),g.c.id).limit(limit+1).offset(offset)).mappings().all()
    return {"items":[_gate_record(c,project,x) for x in rows[:limit]],"limit":limit,"offset":offset,"has_more":len(rows)>limit}

def _gate_record(c,project,row):
    if row["criteria"].get("fixture_comparison_sha256")!=p.digest(row["summary"]) or row["criteria"].get("status")!="BLOCKED" or row["criteria"].get("release_eligible") is not False:
        _conflict("release evidence integrity mismatch")
    d=t["gate_decisions"]
    decisions=c.execute(select(d.c.reviewer_id,d.c.decision,d.c.reason).where(d.c.project_id==project,d.c.gate_id==row["id"]).order_by(d.c.reviewer_id)).mappings().all()
    if any(x["decision"] not in {"BLOCKED","REJECTED"} for x in decisions):_conflict("invalid synthetic release decision")
    return dict(row)|{"decisions":[dict(x) for x in decisions]}

def gate(c,actor,project,gid):
    authorize(c,actor,project,Permission.READ)
    g,b=t["release_gates"],t["paired_comparisons"]
    row=c.execute(select(g.c.id,g.c.criteria,b.c.summary,g.c.created_at).select_from(g.join(b,(g.c.comparison_id==b.c.id)&(g.c.project_id==b.c.project_id)))
        .where(g.c.project_id==project,g.c.id==gid,g.c.criteria["schema"].astext=="tf-local-release-block-v1")).mappings().one_or_none()
    if row is None:raise LookupError("scoped release gate unavailable")
    return _gate_record(c,project,row)

def decide_gate(c,actor,project,gid,comparison_sha,decision,correlation):
    authorize(c,actor,project,Permission.REVIEW);_lock(c,project)
    row=gate(c,actor,project,gid)
    if comparison_sha!=row["criteria"]["fixture_comparison_sha256"]:_conflict("comparison digest mismatch")
    _,proposal=_hypothesis(c,actor,project,UUID(row["summary"]["hypothesis_id"]))
    if proposal["author_id"]==str(actor.user_id):raise AuthorizationError("author cannot review own release gate")
    if decision not in {"BLOCKED","REJECTED"}:raise ValueError("synthetic release cannot be approved")
    reason="EXTERNAL_ACCEPTANCE_PENDING" if decision=="BLOCKED" else "REVIEWER_REJECTED_SYNTHETIC_RELEASE"
    ident=p.identity(project,"release-disposition",str(gid)+":"+str(actor.user_id))
    p._ensure(c,"gate_decisions",project,ident,gate_id=gid,reviewer_id=actor.user_id,decision=decision,reason=reason)
    _audit(c,actor,project,"FIXTURE_RELEASE_DISPOSITION_RECORDED",correlation,{"gate_id":str(gid),"decision":decision,"comparison_sha256":comparison_sha})
    return {"decision":decision,"release_eligible":False}

def export_gate(c,actor,project,gid,correlation):
    row=gate(c,actor,project,gid)
    value=json.loads(json.dumps(row,default=str))
    data=p.canonical(value)
    _audit(c,actor,project,"FIXTURE_RELEASE_EVIDENCE_EXPORTED",correlation,{"gate_id":str(gid),"sha256":sha256(data).hexdigest()})
    return data
