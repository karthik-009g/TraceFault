"""Corrupt independent audit inputs in private temporary copies only."""
import json,shutil,sys,tempfile
from pathlib import Path
from review_rag_evaluation import review
def main():
    d=Path(sys.argv[1]);results={}
    for name,change in (
        ("false_generation_pass",lambda a:a["records"][0]["output"].update(answer="wrong")),
        ("inflated_recall",lambda a:a["summary"]["retrieval"]["1"].update(recall=1.0)),
        ("latency_drift",lambda a:a["records"][0]["output"].update(retrieval_latency_ns=0))):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);shutil.copytree(d,p,dirs_exist_ok=True)
            f=p/"rag-evaluation.json";a=json.loads(f.read_bytes());change(a);f.write_text(json.dumps(a))
            try:review(p)
            except ValueError as e:results[name]={"rejected":True,"reason":str(e)}
            else:raise RuntimeError("false green: "+name)
    (d/"rag-evaluation-negative-controls.json").write_text(json.dumps(results,indent=2,sort_keys=True)+"\n");print(json.dumps(results,sort_keys=True))
if __name__=="__main__":main()
