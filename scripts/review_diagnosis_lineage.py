"""Standalone raw cross-domain replay lineage verification, no SUT imports."""
import json,hashlib,sys
from pathlib import Path
from collections import Counter
def require(ok,msg):
    if not ok:raise ValueError(msg)
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def signature(r):return tuple(r[k] for k in ("snapshot_sha256","artifact_sha256","verdict","output_sha256","protected_before_sha256","protected_restored_sha256"))
def review(d):
    p=d/"diagnosis-interventions.json";data=json.loads(p.read_bytes());sha=(d/"tested-sha.txt").read_text().strip()
    require(data["tested_sha"]==sha and data["provider_invocation"]=="NOT_APPLICABLE" and data["reviewer_identity"]=="SYNTHETIC_TEST_ROLE_NOT_AUTHENTICATED" and data["release_eligible"] is False,"scope")
    reports=data["reports"];require(len(reports)==8 and len(data["rejections"])==8,"coverage")
    rejected={r["hypothesis_sha256"] for r in data["rejections"] if r["result"]=={"classification":"REVIEWER_REJECTED","replays":0,"release_eligible":False}}
    require(len(rejected)==8,"review rejection")
    runs={};trace_ids=set();span_ids=set();counts=Counter();domains=Counter();hypotheses=set();snapshots=set()
    asset={"SQL":"database","RAG":"corpus","AGENT":"database","DATA_ML":"data"}
    stage={"SQL":"SQL_GENERATION","RAG":"RAG_RETRIEVAL","AGENT":"AGENT_PLANNING","DATA_ML":"ML_SCORE"}
    for r in reports:
        s,h,v=r["snapshot"],r["hypothesis"],r["review"];sp=digest(s);hp=digest(h)
        require(hp in rejected and hp not in hypotheses and v["hypothesis_sha256"]==hp and v["approved"] is True and v["reviewer_id"].casefold()!=h["author_id"].casefold(),"review scope")
        hypotheses.add(hp);snapshots.add(sp)
        dom=s["domain"];require(h["domain"]==dom and h["stage"]==stage[dom] and h["snapshot_sha256"]==sp and bool(h["uncertainty"]),"hypothesis")
        pins=dict(s["assets"]);require(len(pins)==6 and set(pins)=={"sut","data","auth","environment","labels",asset[dom]} if dom!="DATA_ML" else set(pins)=={"sut","data","auth","environment","labels","model"},"snapshot asset inventory")
        source,replacement=r["source"],r["replacement"]
        def ah(a):return digest([a["stage"],json.loads(a["content_json"])])
        a,b=ah(source),ah(replacement)
        require(source["stage"]==replacement["stage"]==h["stage"] and a!=b and (a,b)==(h["source_artifact_sha256"],h["replacement_artifact_sha256"]),"substitution")
        require(digest(r["baseline"])==h["baseline_run_sha256"] and signature(r["baseline"])==signature(r["repeated"]),"baseline drift")
        for k in ("baseline","repeated","intervened"):
            run=r[k];rh=digest(run)
            require(run["snapshot_sha256"]==sp and run["artifact_sha256"]==(b if k=="intervened" else a) and run["protected_before_sha256"]==run["protected_restored_sha256"]==pins[asset[dom]],"run state or snapshot binding")
            require(digest(json.loads(run["evidence_json"])["output"])==run["output_sha256"],"output hash")
            if rh in runs:continue
            spans=json.loads(run["trace_json"]);by={x["span_id"]:x for x in spans};roots=[x for x in spans if x["parent_id"] is None]
            require(len(by)==len(spans) and len(roots)==1 and roots[0]["stage"]=="CASE" and roots[0]["attributes"]["domain"]==dom,"trace root")
            root=roots[0];tid=root["trace_id"];require(tid not in trace_ids,"reused trace");trace_ids.add(tid)
            for x in spans:
                sid=x["span_id"];require(sid not in span_ids and x["trace_id"]==tid and x["status"]=="OK" and x["start_ns"]<=x["end_ns"],"trace identity or status");span_ids.add(sid)
                y=x;seen={sid}
                while y is not root:
                    parent=by.get(y["parent_id"])
                    require(parent is not None and parent["span_id"] not in seen and parent["start_ns"]<=y["start_ns"]<=y["end_ns"]<=parent["end_ns"],"trace parent/time")
                    seen.add(parent["span_id"]);y=parent
            runs[rh]=len(spans)
        require(r["baseline"]["verdict"]==r["repeated"]["verdict"]=="FAIL" and r["intervened"]["verdict"]==h["predicted_verdict"],"prediction mismatch")
        cl="INTERVENTION_SUPPORTED" if h["predicted_verdict"]=="PASS" else "NEGATIVE_CONTROL_CONSISTENT"
        require(r["classification"]==cl and r["replays"]==2 and r["protected_restored"] is True and r["release_eligible"] is False,"classification or release")
        counts[cl]+=1;domains[dom]+=1
    require(len(snapshots)==4 and len(runs)==20 and len(span_ids)==75 and set(domains)==set(asset) and set(domains.values())=={2},"domain/run/span coverage")
    return {"schema":"tf-independent-replay-review-v1","tested_sha":sha,"source_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"snapshots":len(snapshots),"hypotheses":len(hypotheses),"rejected_reviews":len(rejected),"unique_runs":len(runs),"spans":len(span_ids),"domains":dict(domains),"classifications":dict(counts),"scope":"CONTROLLED_REFERENCE_ONLY","release_eligible":False}
if __name__=="__main__":
    d=Path(sys.argv[1]);r=review(d);(d/"diagnosis-independent-review.json").write_text(json.dumps(r,indent=2,sort_keys=True)+"\n");print(json.dumps(r,sort_keys=True))
