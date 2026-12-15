"""Validate pending receipt bytes and hypothetical chain without changing acceptance."""
from pathlib import Path
import argparse,copy,json
from verify_blueprint_ledger import read,verify_receipts,progress,blob,ROOT,require

def main():
    p=argparse.ArgumentParser();p.add_argument("--output",type=Path);a=p.parse_args()
    ledger=read(ROOT/"docs/TASK_LEDGER.json")
    official_path=ROOT/"docs/receipts/INDEX.json"
    before=official_path.read_bytes()
    index=json.loads(before)
    verified=verify_receipts(ROOT,ledger,index)
    hypothetical=copy.deepcopy(index)
    pending=[]
    for tid in ("TF028","TF029","TF030","TF031","TF032","TF033"):
        path="docs/receipt_candidates/"+tid+".json";raw=(ROOT/path).read_bytes();r=json.loads(raw)
        require(r["checkpoint"]==tid and r["acceptance_status"]=="CANDIDATE_NOT_INDEXED","not a candidate")
        require(r["requires_owner_approval"]=="TF028_PROVISIONAL_SECTION4_SPECIFICATION","approval barrier missing")
        if tid in verified:continue
        v=r["verification"]
        hypothetical["reviewed_receipts"].append({"path":path,"blob":blob(raw),"tasks":[tid],
            "sha":r["tested_sha"],"run":v["workflow_run_id"],"job":v["job_id"],"format":"v1",
            "decision":"VERIFIED","review_basis":"HYPOTHETICAL IN-MEMORY VALIDATION ONLY: "+r["review_basis"]})
        pending.append(tid)
    candidate=verify_receipts(ROOT,ledger,hypothetical)
    require(official_path.read_bytes()==before,"official index changed")
    report={"official":progress(ledger,verified),"hypothetical_if_owner_approves_and_reviews_index":progress(ledger,candidate),
            "pending":pending,"owner_approval_recorded":(ROOT/"docs/audit/TF028_OWNER_APPROVAL.json").is_file(),"index_mutated":False,
            "scope":"INTEGRITY_DRY_RUN_NOT_ACCEPTANCE","release_eligible":False}
    print(json.dumps(report,sort_keys=True))
    if a.output:a.output.write_text(json.dumps(report,indent=2)+"\n")
if __name__=="__main__":main()
