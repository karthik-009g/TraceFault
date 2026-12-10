"""Fail-closed foundation reporting. Not the G3 adequacy or release engine."""
from hashlib import sha256
import json
from uuid import uuid5,uuid4
from sqlalchemy import select
from tracefault.core.contracts import CaseRecord,ExperimentMode,Assessment
from tracefault.db.models import tables as t

def output_digest(output):
    return sha256(json.dumps(output,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def live_receipt(conn,project,run_id,case_id,output,http_status):
    a=t["audit_events"]
    marker=uuid5(run_id,str(case_id))
    rows=conn.execute(select(a.c.details).where(a.c.project_id==project,
        a.c.action=="SUT_OBSERVATION_CONFIRMED",a.c.correlation_id==str(marker))).scalars().all()
    return len(rows)==1 and rows[0]=={"run_id":str(run_id),"dataset_case_id":str(case_id),
        "output_sha256":output_digest(output),"http_status":http_status}

def assess(result,oracle,*,evaluator_id,evaluator_version,evidence_ids):
    """Only independent oracle output may supply a verdict; exceptions are not PASS."""
    basis="one completed execution with independent observation"
    if result.status!="COMPLETED":
        return Assessment(evaluator_id=evaluator_id,evaluator_version=evaluator_version,status="NOT_EVALUATED",
            verdict="NOT_EVALUATED",denominator_basis=basis)
    try:
        verdict=oracle(result.observation.output)
        if verdict not in ("PASS","FAIL"): raise ValueError("invalid oracle verdict")
        return Assessment(evaluator_id=evaluator_id,evaluator_version=evaluator_version,status="ASSESSED",
            verdict=verdict,evidence_ids=evidence_ids,denominator_basis=basis)
    except Exception:
        return Assessment(evaluator_id=evaluator_id,evaluator_version=evaluator_version,status="ERROR",
            verdict="NOT_EVALUATED",error="ORACLE_ERROR",denominator_basis=basis)

def summarize(records,*,mode):
    """One explicit mode; no legacy dict/report import, duplicate or empty green."""
    mode=ExperimentMode(mode)
    counts={"PASS":0,"FAIL":0,"INCONCLUSIVE":0,"NOT_EVALUATED":0}
    seen=set()
    for record in records:
        if not isinstance(record,CaseRecord): raise ValueError("typed case records required")
        record=CaseRecord.model_validate(record.model_dump(mode="json"))
        if record.execution_mode!=mode: raise ValueError("mixed execution provenance")
        key=(record.run_id,record.case_id)
        if key in seen: raise ValueError("duplicate case")
        seen.add(key)
        counts[record.oracle_verdict.value]+=1
    assessed=counts["PASS"]+counts["FAIL"]
    return {"mode":mode.value,"total":len(seen),"assessed":assessed,"counts":counts,
        "pass_rate":counts["PASS"]/assessed if assessed else None,
        "status":"NO_EVALUATED_CASES" if not assessed else "ASSESSED_ONLY",
        "release_eligible":False}
