"""Verify false evidence does not become a green result; mutate private copies."""
import json,shutil,tempfile,sys
from pathlib import Path
from review_ml_metrics import review
d=Path(sys.argv[1]);results={}
def bad_metric(a):a["evaluation"]["overall"]["roc_auc"]=1.
def bad_witness(a):next(r for r in a["records"] if r["classification"]=="VALID_NON_EQUIVALENT")["evaluation"]["verdict"]="PASS"
def bad_pair(a):a["records"][0]["candidate"]["probability"]=.123456
for name,file,mutate in (("inflated_auc","ml-benchmark.json",bad_metric),("false_pass","ml-mutation-campaign.json",bad_witness),("paired_score_drift","ml-paired-benchmark.json",bad_pair)):
    with tempfile.TemporaryDirectory() as t:
        p=Path(t);shutil.copytree(d,p,dirs_exist_ok=True);f=p/file;a=json.loads(f.read_bytes());mutate(a);f.write_text(json.dumps(a))
        try:review(p)
        except ValueError as e:results[name]={"rejected":True,"reason":str(e)}
        else:raise RuntimeError("false green: "+name)
(d/"ml-metrics-negative-controls.json").write_text(json.dumps(results,sort_keys=True,indent=2)+"\n")
print(json.dumps(results,sort_keys=True))
