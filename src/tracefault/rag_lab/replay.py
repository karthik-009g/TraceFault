"""TF044 local actual-stage reproduction. External provider/human review remains open."""
import json
from hashlib import sha256
from uuid import uuid4
from dataclasses import asdict
from tracefault.rag_lab.mutations import campaign, execute_variant, stable_output
from tracefault.rag_lab.reference import Reference
from tracefault.rag_lab.ground_truth import cases
from tracefault.traces.capture import Capture

def deterministic(value):
    if isinstance(value,dict):
        return {k:deterministic(v) for k,v in value.items() if k not in ("retrieval_latency_ns","generation_latency_ns","tested_sha")}
    if isinstance(value,(list,tuple)):return [deterministic(x) for x in value]
    return value

def replay(raw,*,expected_sha256,corpus,trace_all=False):
    if type(trace_all) is not bool:raise ValueError('explicit trace mode required')
    if type(raw) is not bytes or not 0<len(raw)<=16*1024*1024 or sha256(raw).hexdigest()!=expected_sha256:
        raise ValueError("pinned campaign artifact mismatch")
    def unique(pairs):
        d={}
        for k,v in pairs:
            if k in d:raise ValueError("duplicate evidence key")
            d[k]=v
        return d
    recorded=json.loads(raw,object_pairs_hook=unique)
    current=campaign(corpus)
    if deterministic(recorded)!=deterministic(current):
        raise ValueError("actual campaign reproduction mismatch")
    ref=Reference(corpus);by_id={c.case_id:c for c in cases(corpus)}
    seen=set();traces=[]
    for r in recorded["records"]:
        family=r["family"]
        if not r.get("qualifies") or (not trace_all and family in seen):continue
        seen.add(family);case=by_id[r["case_id"]]
        for kind,variant in (("baseline","healthy"),("candidate",r["variant"])):
            cap=Capture(uuid4(),uuid4(),uuid4())
            try:
                with cap.span("CASE",{"domain":"RAG"},payload_withheld=True):
                    actual=execute_variant(ref,case,variant,r["context"],capture=cap)
                spans=cap.records()
                if stable_output(actual)!=stable_output(r[kind]):raise ValueError("traced reproduction drift")
                if [s.stage.value for s in spans]!=["CASE","RETRIEVE","GENERATE"] or any(s.parent_id!=spans[0].span_id for s in spans[1:]):
                    raise ValueError("trace ancestry mismatch")
                traces.append({"family":family,"case_id":case.case_id,"kind":kind,
                    "spans":[asdict(s) for s in spans],"output":stable_output(actual)})
            finally:cap.close()
    return {"source_sha256":expected_sha256,"reproduced_records":len(recorded["records"]),
            "traced_runs":len(traces),"traces":traces,"provider_invocation":"NOT_APPLICABLE",
            "human_review":"NOT_REVIEWED","release_eligible":False}
