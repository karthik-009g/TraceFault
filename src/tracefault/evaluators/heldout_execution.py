"""TF037 reproducible held-out execution receipts.

The custodian must pin the freeze and plan independently before execution.
Raw observations are digest-bound; this checks recorded lineage, not reviewer
identity, secret custody, actual execution authenticity or semantic truth.
"""
from hashlib import sha256
import json
from tracefault.evaluators.heldout import clean, digest, canonical, reveal, check_hash
from tracefault.datasets.registry import canonical_digest

def require(ok,message):
    if not ok:raise ValueError(message)

def plan(freeze,*,expected_freeze_sha256,public,hidden,nonce,evaluator_sha256,rubric_sha256,environment_sha256,seed,controls):
    verified=reveal(freeze,expected_freeze_sha256=expected_freeze_sha256,public=public,hidden=hidden,
                    nonce=nonce,evaluator_sha256=evaluator_sha256,rubric_sha256=rubric_sha256,
                    environment_sha256=environment_sha256,seed=seed)
    cases=clean(hidden).cases
    require(len(cases)<=1000,"bounded hidden case count")
    require(type(controls) is dict and set(controls)=={c.case_key for c in cases},"exact control inventory required")
    require(all(type(v) is str and v in ("HEALTHY","KNOWN_BAD","UNCLASSIFIED") for v in controls.values()),"typed control roles")
    require({"HEALTHY","KNOWN_BAD"}<=set(controls.values()),"both positive and negative controls required")
    rows=[]
    for c in cases:
        require(bool(c.accepted_outputs),"exact-output labels required for this witness profile")
        ch=digest(c.model_dump(mode="json"))
        rows.append({"case_id":c.case_key,"case_sha256":ch,"split":c.split.value,
                     "label_sha256":digest(list(c.accepted_outputs)),"control":controls[c.case_key],
                     "execution_id":digest(["tf-heldout-exec-v1",verified["freeze_sha256"],seed,ch])})
    # Seeded order without interpreter-dependent random/shuffle behavior.
    rows.sort(key=lambda x:digest([seed,x["execution_id"]]))
    return {"schema":"tf-heldout-execution-plan-v1","freeze_sha256":verified["freeze_sha256"],
            "hidden_sha256":verified["hidden_sha256"],"seed":seed,"cases":rows,
            "scope":"EXACT_OUTPUT_RECORDED_LINEAGE","independent_hidden_set_verified":False}

def verify(plan,hidden,receipts,*,expected_plan_sha256):
    check_hash(expected_plan_sha256)
    require(digest(plan)==expected_plan_sha256 and plan["schema"]=="tf-heldout-execution-plan-v1","pinned execution plan mismatch")
    hidden=clean(hidden)
    require(canonical_digest(hidden)==plan["hidden_sha256"],"hidden dataset drift")
    rows=plan["cases"]
    require(type(rows) is list and 0<len(rows)<=1000,"bounded plan required")
    by={c.case_key:c for c in hidden.cases}
    require(len(rows)==len(by) and {x["case_id"] for x in rows}==set(by),"plan coverage mismatch")
    require(type(receipts) is dict and set(receipts)=={x["execution_id"] for x in rows},"receipt coverage mismatch")
    result=[]
    for row in rows:
        case=by[row["case_id"]]
        ch=digest(case.model_dump(mode="json"))
        require(row["case_sha256"]==ch and row["label_sha256"]==digest(list(case.accepted_outputs))
                and row["split"]==case.split.value
                and row["execution_id"]==digest(["tf-heldout-exec-v1",plan["freeze_sha256"],plan["seed"],ch]),"case lineage drift")
        raw,pinned=receipts[row["execution_id"]]
        check_hash(pinned)
        require(type(raw) is bytes and 0<len(raw)<=1048576 and sha256(raw).hexdigest()==pinned,"observation bytes/digest mismatch")
        obj=json.loads(raw)
        require(canonical(obj)==raw,"noncanonical observation")
        require(set(obj)=={"execution_id","case_sha256","plan_sha256","status","output"} and
                obj["execution_id"]==row["execution_id"] and obj["case_sha256"]==ch and
                obj["plan_sha256"]==expected_plan_sha256,"observation scope mismatch")
        require(obj["status"] in ("COMPLETED","ERROR","UNAVAILABLE"),"unknown observation status")
        if obj["status"]!="COMPLETED":
            require(obj["output"] is None,"failed execution carries output")
            verdict="NOT_EVALUATED"
        else:
            verdict="PASS" if any(canonical(obj["output"])==canonical(v) for v in case.accepted_outputs) else "FAIL"
        expected={"HEALTHY":"PASS","KNOWN_BAD":"FAIL","UNCLASSIFIED":None}[row["control"]]
        result.append({"execution_id":row["execution_id"],"case_id":row["case_id"],"control":row["control"],
                       "status":obj["status"],"verdict":verdict,"expected_control_verdict":expected,
                       "control_witnessed":expected is not None and expected==verdict,"observation_sha256":pinned})
    controls=[r for r in result if r["expected_control_verdict"] is not None]
    return {"schema":"tf-heldout-execution-review-v1","plan_sha256":expected_plan_sha256,
            "records":result,"all_controls_witnessed":bool(controls) and all(r["control_witnessed"] for r in controls),
            "independent_hidden_set_verified":False,"release_eligible":False,
            "scope":"RECORDED_EXACT_OUTPUT_CONTROL_CHECK_NOT_INDEPENDENT_HIDDEN_BENCHMARK"}
