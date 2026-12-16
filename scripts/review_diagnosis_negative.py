"""Private-copy negative controls for the independent replay verifier."""
import json,shutil,sys,tempfile
from pathlib import Path
from review_diagnosis_lineage import review
d=Path(sys.argv[1]);out={}
for name,mutate in (("false_causal_support",lambda x:x["reports"][1].update(classification="INTERVENTION_SUPPORTED")),
    ("snapshot_drift",lambda x:x["reports"][0]["snapshot"].update(seed=0)),
    ("forged_reviewer",lambda x:x["reports"][0]["review"].update(reviewer_id="SYNTHETIC-AUTHOR"))):
    with tempfile.TemporaryDirectory() as t:
        p=Path(t);shutil.copytree(d,p,dirs_exist_ok=True);f=p/"diagnosis-interventions.json"
        x=json.loads(f.read_bytes());mutate(x);f.write_text(json.dumps(x))
        try:review(p)
        except ValueError as e:out[name]={"rejected":True,"reason":str(e)}
        else:raise RuntimeError("false green "+name)
(d/"diagnosis-negative-controls.json").write_text(json.dumps(out,indent=2,sort_keys=True)+"\n")
print(json.dumps(out,sort_keys=True))
