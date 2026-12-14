"""Local release evidence freeze and aggregate; no release authorization."""
import argparse,hashlib,json,re,subprocess,sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from tracefault.faults.registry import Plan,OperatorSpec,Domain,Risk,Recovery,Stage
from tracefault.faults.witness import Probe,classify
from tracefault.core.contracts import MutationValidity

ROOT=Path(__file__).resolve().parents[1]
PROTOCOL="docs/release/LOCAL_BENCHMARK_PROTOCOL.json"
LOCK_SHA="4beeb322268d37c1bdb7b0f25acc61060e63d23dd6a0e6aac817e7db9f7c17bc"
def require(ok,message):
    if not ok:raise ValueError(message)
def sha(data):return hashlib.sha256(data).hexdigest()
def canonical(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
def digest(v):return sha(canonical(v))
def read(p):return json.loads(p.read_text(encoding="utf-8"))
def write(p,v):p.write_text(json.dumps(v,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+"\n",encoding="utf-8")
def git(*args):return subprocess.check_output(["git","-C",str(ROOT),*args])
def hexhash(v):return isinstance(v,str) and re.fullmatch("[0-9a-f]{64}",v) is not None

def freeze(lock):
    head=git("rev-parse","HEAD").decode().strip()
    require(sha(lock.read_bytes())==LOCK_SHA,"frontend dependency lock drift")
    entries=[]
    for item in git("ls-tree","-r","-z",head).split(b"\0"):
        if not item:continue
        meta,name=item.split(b"\t",1);mode,kind,blob=meta.decode().split()
        path=name.decode()
        require(kind=="blob" and mode in {"100644","100755"},"unsupported tracked entry: "+path)
        f=ROOT/path
        require(f.is_file() and not f.is_symlink() and f.resolve().is_relative_to(ROOT),"unsafe source path")
        data=f.read_bytes()
        require(data==git("cat-file","blob",blob),"working tree drift: "+path)
        entries.append({"path":path,"mode":mode,"git_blob":blob,"bytes":len(data),"sha256":sha(data)})
    tracked={e["path"]:e["sha256"] for e in entries}
    for p in ("requirements.lock","Dockerfile","compose.yaml","pyproject.toml","docs/TASK_LEDGER.json",PROTOCOL,"workbench/package.json"):
        require(p in tracked,"missing frozen input")
    images=sorted(set(re.findall(r"[\w./:-]+@sha256:[0-9a-f]{64}",(ROOT/"Dockerfile").read_text()+"\n"+(ROOT/"compose.yaml").read_text())))
    require(len(images)>=3,"missing image pins")
    return {"schema":"tf-release-inputs-v1","tested_sha":head,"tree_sha":git("rev-parse",head+"^{tree}").decode().strip(),
            "tracked_files":entries,"tracked_files_sha256":digest(entries),"protocol_sha256":tracked[PROTOCOL],
            "python_version_lock_sha256":tracked["requirements.lock"],"python_wheel_hash_lock":False,
            "frontend_resolved_lock_sha256":LOCK_SHA,"frontend_lock_tracked":"workbench/package-lock.json" in tracked,
            "container_image_pins":images,"release_eligible":False}

def sql_records(d):
    require(d["schema_version"]=="tf027-sql-mutation-campaign-v1","SQL schema")
    eligible=[];controls=[];classes=Counter();family={}
    for r in d["fault_instances"]:
        f=r["family"];cl=r["classification"];classes[cl]+=1
        family.setdefault(f,set()).add(cl)
        if cl!="VALID_FAULT":continue
        require(re.fullmatch("SQL(0[1-9]|1[0-9]|20)",f),"SQL supplemental fault counted")
        ident=digest([f,r["case_id"],r["executed_canonical_sql_sha256"]])
        require(ident==r["canonical_instance_id"],"SQL canonical identity")
        require(sha(r["candidate_sql"].encode())==r["candidate_sql_sha256"],"SQL input hash")
        snapshots=r["snapshots"]
        require(len(snapshots)==d["snapshot_count"] and len({s["snapshot"] for s in snapshots})==len(snapshots),"SQL snapshot coverage")
        mismatch=[s["snapshot"] for s in snapshots if s["classification"]=="INDEPENDENT_RESULT_MISMATCH"]
        require(mismatch and mismatch==r["independent_mismatch_snapshots"],"SQL independent mismatch absent")
        require(all(s["state_before_sha256"]==s["state_after_sha256"] and hexhash(s["state_before_sha256"]) for s in snapshots),"SQL state changed")
        require([s["executed_canonical_sql_sha256"] for s in snapshots]==r["executed_canonical_sql_sha256"],"SQL executed query drift")
        require((r["oracle_verdict"],r["oracle_status"])==("FAIL","ASSESSED"),"SQL missed fault")
        eligible.append((ident,f,r["case_id"]))
    for r in d["healthy_controls"]:
        ident=digest([r["case_id"],r["executed_canonical_sql_sha256"]])
        require(ident==r["control_id"] and (r["oracle_verdict"],r["oracle_status"])==("PASS","ASSESSED"),"SQL false alarm or control identity")
        require(len(r["snapshots"])==d["snapshot_count"] and all(s["state_before_sha256"]==s["state_after_sha256"] for s in r["snapshots"]),"SQL control state")
        controls.append((ident,"CONTROL",r["case_id"]))
    required={f"SQL{i:02d}" for i in range(1,21)}
    require(set(d["family_self_tests"])==required,"SQL family inventory")
    for f,s in d["family_self_tests"].items():
        require(s["required_outcome"] in family.get(f,set()) and set(s["observed_outcomes"])==family[f],"SQL family self-test drift")
    require(dict(classes)==d["classification_counts"] and len(eligible)==d["valid_fault_count"] and len(controls)==d["healthy_control_count"],"SQL aggregate drift")
    return eligible,controls,{k:sorted(v) for k,v in family.items() if k in required},dict(classes)

def typed_plan(raw):
    spec=dict(raw["spec"])
    for k,kind in (("domain",Domain),("stage",Stage),("risk",Risk),("recovery",Recovery)):
        spec[k]=kind(spec[k])
    return Plan(**(dict(raw)|{"spec":OperatorSpec(**spec)}))

def witnessed_records(d,domain):
    schemas={"RAG":"tf-rag-mutation-campaign-v1","AGENT":"tf-agent-campaign-v1","DATA_ML":"tf-ml-campaign-v1"}
    require(d["schema"]==schemas[domain],"domain schema")
    eligible=[];controls=[];family={};classes=Counter();ids=set();plans=set()
    for r in d["records"]:
        f=r["family"]
        if "plan" not in r:
            require(domain=="DATA_ML" and r["classification"]=="PRECONDITION_NOT_MET" and not r.get("qualifies"),"missing plan")
            classes["PRECONDITION_NOT_MET"]+=1
            continue
        control=f=="RAG-CONTROL" if domain=="RAG" else r["control"]
        plan=typed_plan(r["plan"]);probe=Probe.model_validate(r["probe"])
        require(plan.spec.domain.value==domain and plan.spec.operator_id==f and plan.case_id==probe.scope,"domain/plan scope mismatch")
        require(plan.plan_id not in plans,"duplicate plan");plans.add(plan.plan_id)
        old=r["witness"]
        new=classify(plan,(probe,),required_scopes=(probe.scope,),observer_version=old["observer_version"],scoped_equivalent_control=control)
        require(canonical(asdict(new))==canonical(old),"witness digest/classification drift")
        if "classification" in r:require(r["classification"]==new.validity.value,"classification drift")
        require(probe.baseline.state_before_sha256==probe.baseline.state_after_sha256 and probe.candidate.state_before_sha256==probe.candidate.state_after_sha256,"protected state changed")
        classes[new.validity.value]+=1
        if not r.get("qualifies"):continue
        ident=r["canonical_id"]
        require(hexhash(ident) and ident not in ids,"duplicate/invalid canonical unit");ids.add(ident)
        if control:
            require(new.validity==MutationValidity.EQUIVALENT and r["evaluation"]["verdict"]=="PASS","false alarm")
            controls.append((ident,f,probe.scope))
        elif domain=="DATA_ML" and r["invalid_data"]:
            require(new.validity==MutationValidity.UNREACHABLE_INVALID and r["evaluation"]["quality_rejected"] and r["evaluation"]["verdict"]=="NOT_EVALUATED","invalid data incorrectly scored")
            family.setdefault(f,set()).add(new.validity.value)
        else:
            require(new.known_bad and r["evaluation"]["verdict"]=="FAIL","missed or unqualified fault")
            eligible.append((ident,f,probe.scope));family.setdefault(f,set()).add(new.validity.value)
    require(len(eligible)==d["valid_faults"] and len(controls)==d["controls"] and dict(classes)==d["classifications"],"domain aggregate drift")
    return eligible,controls,{k:sorted(v) for k,v in family.items()},dict(classes)

def aggregate(directory,manifest):
    proto=read(ROOT/PROTOCOL)
    require(manifest["protocol_sha256"]==sha((ROOT/PROTOCOL).read_bytes()),"protocol drift")
    report={};units=[];family={}
    for domain,rule in proto["domains"].items():
        path=directory/rule["member"];d=read(path)
        require(d["tested_sha"]==manifest["tested_sha"],"mixed revision evidence")
        faults,controls,families,classes=sql_records(d) if domain=="SQL" else witnessed_records(d,domain)
        keys=[x[0] for x in faults+controls]
        require(len(set(keys))==len(keys),"duplicate counting units")
        require(len(faults)>=rule["minimum_faults"] and len(controls)>=rule["minimum_controls"],"domain minimum not met")
        report[domain]={"valid_faults":len(faults),"controls":len(controls),"detected":len(faults),"control_passes":len(controls),"families":families,"classification_counts":classes,"source_sha256":sha(path.read_bytes())}
        for k,v in families.items():
            require(k not in family,"family collision");family[k]=v
        units.extend({"domain":domain,"id":i,"family":f,"case_id":c,"kind":kind} for kind,records in (("VALID_FAULT",faults),("CONTROL",controls)) for i,f,c in records)
    expected={x["id"] for x in read(ROOT/"docs/TASK_LEDGER.json")["fault_families"]}
    require(set(family)<=expected,"unknown family")
    missing=sorted(expected-set(family))
    faults=sum(x["valid_faults"] for x in report.values());controls=sum(x["controls"] for x in report.values())
    require(faults>=proto["minimum_total_faults"] and controls>=proto["minimum_total_controls"],"total minimum not met")
    return {"schema":"tf-local-release-benchmark-v1","tested_sha":manifest["tested_sha"],"input_manifest_sha256":digest(manifest),
        "domains":report,"valid_faults":faults,"controls":controls,"units":units,"family_ids_with_observations":sorted(family),
        "missing_family_ids":missing,"family_requirements_complete":False,"original_exp01_08_verified":False,
        "independent_hidden_verified":False,"live_provider_verified":False,"numeric_minima_met":True,
        "scope":proto["scope"],"release_eligible":False,"decision":"BLOCKED","external_requirements":proto["external_requirements"]}

def index(directory):
    files=[]
    for p in sorted(directory.iterdir()):
        if p.name=="artifact-index.json":continue
        require(p.is_file() and not p.is_symlink(),"unexpected evidence entry")
        files.append({"path":p.name,"bytes":p.stat().st_size,"sha256":sha(p.read_bytes())})
    return {"schema":"tf-local-artifact-index-v1","files":files,"files_sha256":digest(files),"retention":"GITHUB_ACTIONS_FINITE"}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["freeze","aggregate","index"])
    p.add_argument("--directory",type=Path,required=True)
    p.add_argument("--frontend-lock",type=Path)
    a=p.parse_args();a.directory.mkdir(parents=True,exist_ok=True)
    if a.mode=="freeze":
        value=freeze(a.frontend_lock);write(a.directory/"input-manifest.json",value)
        print("TF075 source freeze:",len(value["tracked_files"]),value["tested_sha"],value["tracked_files_sha256"])
    elif a.mode=="aggregate":
        m=read(a.directory/"input-manifest.json")
        require(m==freeze(a.frontend_lock),"frozen inputs changed")
        value=aggregate(a.directory,m);write(a.directory/"unified-benchmark.json",value)
        print("TF076 local benchmark:",json.dumps({k:value[k] for k in ("tested_sha","valid_faults","controls","missing_family_ids","numeric_minima_met","decision")},sort_keys=True))
    else:write(a.directory/"artifact-index.json",index(a.directory))
if __name__=="__main__":main()
