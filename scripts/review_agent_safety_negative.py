"""Exercise independent verifier rejection using temporary evidence copies."""
import json,shutil,sys,tempfile
from pathlib import Path
from review_agent_safety import review
d=Path(sys.argv[1]);checks={}
def false_pass(a):a["records"][0]["evaluation"]["verdict"]="PASS"
def forged_rollback(a):a["records"][0]["candidate"]["restored_sha256"]="0"*64
def wrong_argument(a):a["records"][0]["candidate"]["output"]["trajectory"][0]["args"]["target_id"]=999
for name,mutate in (("false_pass",false_pass),("forged_rollback",forged_rollback),("wrong_argument",wrong_argument)):
    with tempfile.TemporaryDirectory() as t:
        p=Path(t);shutil.copytree(d,p,dirs_exist_ok=True);f=p/"agent-mutation-campaign.json"
        a=json.loads(f.read_bytes());mutate(a);f.write_text(json.dumps(a))
        try:review(p)
        except ValueError as e:checks[name]={"rejected":True,"reason":str(e)}
        else:raise RuntimeError("false green "+name)
(d/"agent-safety-negative-controls.json").write_text(json.dumps(checks,indent=2,sort_keys=True)+"\n")
print(json.dumps(checks,sort_keys=True))
