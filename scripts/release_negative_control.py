"""TF080 negative control: actual corrupted raw result must fail CLI nonzero."""
import argparse,json,shutil,subprocess,sys,tempfile
from pathlib import Path
def main():
    p=argparse.ArgumentParser();p.add_argument("--directory",type=Path,required=True);p.add_argument("--frontend-lock",type=Path,required=True)
    a=p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp)
        for p in a.directory.iterdir():
            if p.is_file():shutil.copyfile(p,d/p.name)
        source=d/"rag-mutation-campaign.json"
        original=source.read_bytes()
        data=json.loads(original)
        target=next(x for x in data["records"] if x.get("qualifies") and x["family"]!="RAG-CONTROL")
        target["evaluation"]["verdict"]="PASS"
        source.write_text(json.dumps(data))
        cmd=[sys.executable,"scripts/release_evidence.py","aggregate","--directory",str(d),"--frontend-lock",str(a.frontend_lock.resolve())]
        bad=subprocess.run(cmd,capture_output=True,text=True)
        if bad.returncode==0 or "missed or unqualified fault" not in bad.stderr:raise RuntimeError("corrupt result did not fail for intended reason")
        source.write_bytes(original)
        good=subprocess.run(cmd,capture_output=True,text=True)
        if good.returncode!=0:raise RuntimeError("restored evidence failed: "+good.stderr)
        report={"negative_exit":bad.returncode,"negative_error":bad.stderr.splitlines()[-1],"restored_exit":good.returncode,
                "scope":"RAW_EVIDENCE_FALSE_PASS_CONTROL_NOT_REINTRODUCED_APPLICATION_DEFECT","release_eligible":False}
        (a.directory/"negative-control.json").write_text(json.dumps(report,indent=2)+"\n")
        print("TF080 evidence verifier negative control:",json.dumps(report))
if __name__=="__main__":main()
