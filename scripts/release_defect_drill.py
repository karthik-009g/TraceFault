"""TF080: reintroduce a critical defect in a disposable clone; never publish it."""
import argparse,hashlib,json,os,subprocess,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
TARGET="src/tracefault/execution/integrity.py"
ORIGINAL=b'"pass_rate":counts["PASS"]/assessed if assessed else None'
DEFECT=b'"pass_rate":counts["PASS"]/assessed if assessed else 1.0'
def sha(data):return hashlib.sha256(data).hexdigest()
def run(args,**kw):return subprocess.run(args,check=True,capture_output=True,**kw).stdout
def main():
    p=argparse.ArgumentParser();p.add_argument("--output",type=Path,required=True);args=p.parse_args()
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    head=run(["git","rev-parse","HEAD"],cwd=ROOT).decode().strip()
    with tempfile.TemporaryDirectory(prefix="tracefault-negative-") as tmp:
        clone=Path(tmp)/"clone"
        run(["git","clone","--quiet","--no-hardlinks","--local",str(ROOT),str(clone)])
        run(["git","checkout","--quiet","--detach",head],cwd=clone)
        target=clone/TARGET;before=target.read_bytes()
        if before.count(ORIGINAL)!=1:raise RuntimeError("critical defect anchor changed")
        env=dict(os.environ,PYTHONPATH=str(clone/"src"),PYTHONDONTWRITEBYTECODE="1")
        actual=run([sys.executable,"-B","-c","from tracefault.execution import integrity;print(integrity.__file__)"],cwd=clone,env=env).decode().strip()
        if Path(actual).resolve()!=target.resolve():raise RuntimeError("test did not import private clone")
        command=[sys.executable,"-B","-m","unittest","discover","-s","tests/unit","-p","test_release_integrity_negative.py","-v"]
        def execute(name):
            r=subprocess.run(command,cwd=clone,env=env,capture_output=True,text=True)
            data=r.stdout+r.stderr;(out/(name+".txt")).write_text(data,encoding="utf-8")
            return r.returncode,data
        base,base_text=execute("application-baseline")
        if base!=0 or "Ran 3 tests" not in base_text:raise RuntimeError("baseline did not pass")
        mutant=before.replace(ORIGINAL,DEFECT,1)
        try:
            target.write_bytes(mutant)
            bad,bad_text=execute("application-mutant")
            if bad==0 or "CRITICAL_EMPTY_DENOMINATOR_FALSE_PASS" not in bad_text or "FAILED (failures=1)" not in bad_text:
                raise RuntimeError("critical defect did not fail its intended assertion")
        finally:target.write_bytes(before)
        restored,restored_text=execute("application-restored")
        if restored!=0 or "Ran 3 tests" not in restored_text or target.read_bytes()!=before:raise RuntimeError("restored implementation did not pass")
        run(["git","diff","--exit-code","HEAD","--"],cwd=clone)
        report={"schema":"tf-critical-defect-revert-v1","tested_sha":head,"path":TARGET,
            "baseline_sha256":sha(before),"mutant_sha256":sha(mutant),"restored_sha256":sha(target.read_bytes()),
            "baseline_exit":base,"mutant_exit":bad,"restored_exit":restored,
            "assertion":"CRITICAL_EMPTY_DENOMINATOR_FALSE_PASS","scope":"ISOLATED_APPLICATION_SOURCE_NEGATIVE_CONTROL",
            "mutant_published":False,"release_eligible":False}
        (out/"application-defect-drill.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
        print(json.dumps(report,sort_keys=True))
if __name__=="__main__":main()
