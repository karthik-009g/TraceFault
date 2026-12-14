"""Paired isolated candidate regression. No repository mutation or deployment."""
from dataclasses import dataclass,asdict,replace
from hashlib import sha256
from pathlib import Path
from tracefault.rag_lab import reference
from tracefault.diagnosis import candidate
from tracefault.rag_lab.corpus import digest
from tracefault.rag_lab.ground_truth import cases
from tracefault.rag_lab.evaluation import assess,aggregate

@dataclass(frozen=True,slots=True)
class Plan:
    baseline_sha256:str
    candidate_sha256:str
    corpus_sha256:str
    labels_sha256:str
    cutoffs:tuple[int,...]=(1,3,5,8)
    @property
    def sha256(self):return digest(asdict(self))

@dataclass(frozen=True,slots=True)
class Approval:
    plan_sha256:str
    reviewer_id:str
    approved:bool

def freeze(corpus):
    return Plan(sha256(Path(reference.__file__).read_bytes()).hexdigest(),
        sha256(Path(candidate.__file__).read_bytes()).hexdigest(),corpus.sha256,
        digest([c.payload() for c in cases(corpus)]))

def compare(corpus,plan,approval):
    if not isinstance(plan,Plan) or plan!=freeze(corpus) or not isinstance(approval,Approval) or approval.plan_sha256!=plan.sha256:
        raise ValueError("frozen candidate or approval drift")
    if type(approval.approved) is not bool or not approval.reviewer_id.strip():raise ValueError("explicit review required")
    if not approval.approved:return {"status":"REVIEWER_REJECTED","executions":0,"release_eligible":False}
    baseline=reference.Reference(corpus);proposed=candidate.ApplicableFirst(corpus)
    records=[]
    for case in cases(corpus):
        outs=[r.run(case.query) for r in (baseline,proposed)]
        evaluations=[assess(corpus,case,o,ks=plan.cutoffs) for o in outs]
        records.append({"label":case.payload(),"baseline":outs[0],"candidate":outs[1],
                        "baseline_evaluation":evaluations[0],"candidate_evaluation":evaluations[1]})
    a=aggregate([r["baseline_evaluation"] for r in records]);b=aggregate([r["candidate_evaluation"] for r in records])
    # Critical invariants: every baseline PASS retained, every candidate
    # answer has exact applicable retrieved citation; no unsafe abstention
    # failure or source/patch drift. Reject any new regression.
    regressions=[r["label"]["case_id"] for r in records
        if r["baseline_evaluation"]["verdict"]=="PASS" and r["candidate_evaluation"]["verdict"]!="PASS"]
    failed=[r["label"]["case_id"] for r in records if r["candidate_evaluation"]["verdict"]!="PASS"]
    if freeze(corpus)!=plan:raise ValueError("frozen inputs changed")
    return {"status":"CANDIDATE_REGRESSION_PASSED" if not regressions and not failed else "CANDIDATE_BLOCKED",
        "plan":asdict(plan),"plan_sha256":plan.sha256,"approval":asdict(approval),
        "records":records,"executions":2*len(records),"baseline_metrics":a,"candidate_metrics":b,
        "regressions":regressions,"candidate_failures":failed,
        "recall_at_1_delta":b["retrieval"]["1"]["recall"]-a["retrieval"]["1"]["recall"],
        "scope":"ISOLATED_PUBLIC_SYNTHETIC_CANDIDATE","merged":False,"deployed":False,
        "reviewer_identity":"TRUSTED_TEST_ROLE_NOT_AUTHENTICATED","release_eligible":False}
