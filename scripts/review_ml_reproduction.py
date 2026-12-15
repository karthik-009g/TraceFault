"""Independent standard-library audit of dataset, fitted coefficients and HTTP replay."""
import hashlib,json,math,sys
from datetime import date,timedelta
from collections import Counter
from statistics import median
from pathlib import Path
def require(ok,msg):
    if not ok:raise ValueError(msg)
def canonical(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
def digest(v):return hashlib.sha256(canonical(v)).hexdigest()
def close(a,b):return math.isclose(a,b,rel_tol=1e-11,abs_tol=1e-11)
def logistic(z):return 1/(1+math.exp(-z)) if z>=0 else math.exp(z)/(1+math.exp(z))
def review(d):
    data=json.loads((d/"ml-dataset.json").read_bytes());b=json.loads((d/"ml-benchmark.json").read_bytes())
    raw=(d/"ml-inference-artifact.json").read_bytes();art=json.loads(raw);http=json.loads((d/"ml-http-replay.json").read_bytes());qc=json.loads((d/"ml-quality-controls.json").read_bytes())
    sha=(d/"tested-sha.txt").read_text().strip()
    require(b["tested_sha"]==http["tested_sha"]==qc["tested_sha"]==sha,"mixed revisions")
    require(data["provenance"]=="SYNTHETIC_GENERATED" and digest(data)==b["dataset_sha256"],"dataset provenance")
    require(canonical(art)==raw and hashlib.sha256(raw).hexdigest()==http["artifact_sha256"],"artifact bytes")
    m=art["model"];pipeline=digest({k:art[k] for k in ("model","validation_sha256","threshold","calibration_rule")})
    require(pipeline==art["pipeline_sha256"]==b["pipeline"]["model_sha256"]==b["evaluation"]["model_sha256"] and m==b["pipeline"]["model"],"pipeline drift")
    names=data["feature_order"];require(names==["tenure_months","monthly_sessions","support_tickets","late_payments","monthly_spend"]==m["feature_order"],"feature order")
    accounts={x["account_id"]:x for x in data["accounts"]};rows=data["rows"];require(len(accounts)==len(data["accounts"])==60 and len(rows)==720,"inventory")
    require(len({r["row_id"] for r in rows})==len({(r["account_id"],r["observed_at"]) for r in rows})==720,"duplicate row")
    groups={};parts={k:[] for k in ("train","validation","test")};nulls=Counter()
    for r in rows:
        require(r["account_id"] in accounts and r["row_id"].startswith(r["account_id"]+"-"),"join lineage")
        ob,fe,la=(date.fromisoformat(r[k]) for k in ("observed_at","features_available_at","label_available_at"))
        require(fe<=ob and la==ob+timedelta(days=30),"feature or label availability")
        p="train" if ob.year<2025 else "validation" if ob.year<2026 else "test"
        require(groups.setdefault(r["account_id"],p)==p,"group overlap")
        require(type(r["label"]) is int and r["label"] in (0,1) and len(r["features"])==5,"row schema")
        for i,(v,hi) in enumerate(zip(r["features"],(120,100,30,12,1000))):
            if v is None:require(i in (1,4),"required null");nulls[names[i]]+=1
            else:require(type(v) in (int,float) and math.isfinite(v) and 0<=v<=hi,"feature contract")
        parts[p].append(r)
    require({k:len(v) for k,v in parts.items()}=={"train":480,"validation":120,"test":120},"split counts")
    for p,rs in parts.items():rs.sort(key=lambda x:x["row_id"]);require(digest(rs)==b["split_sha256"][p],"split digest")
    require(m["train_sha256"]==b["split_sha256"]["train"] and art["validation_sha256"]==b["split_sha256"]["validation"],"training lineage")
    for a,z in (("train","validation"),("validation","test")):
        require(max(x["label_available_at"] for x in parts[a])<min(x["observed_at"] for x in parts[z]),"temporal overlap")
    require(b["quality"]["status"]=="PASS" and not b["quality"]["errors"] and b["quality"]["null_counts"]=={k:nulls[k] for k in names},"quality summary")
    train=parts["train"];n=len(train)
    meds=[float(median([r["features"][i] for r in train if r["features"][i] is not None])) for i in range(5)]
    filled=[[meds[i] if x is None else x for i,x in enumerate(r["features"])] for r in train]
    means=[math.fsum(x[i] for x in filled)/n for i in range(5)]
    scales=[math.sqrt(math.fsum((x[i]-means[i])**2 for x in filled)/n) or 1 for i in range(5)]
    require(all(close(a,z) for k,vals in (("medians",meds),("means",means),("scales",scales)) for a,z in zip(m[k],vals)),"train-only preprocessing mismatch")
    design=[[(v-means[i])/scales[i] for i,v in enumerate(x)] for x in filled]
    weights=[0.]*5;bias=0.
    for _ in range(m["epochs"]):
        errors=[logistic(bias+sum(w*v for w,v in zip(weights,x)))-r["label"] for x,r in zip(design,train)]
        gradient=[sum(e*x[j] for e,x in zip(errors,design))/n+m["l2"]*weights[j] for j in range(5)]
        weights=[w-m["learning_rate"]*g for w,g in zip(weights,gradient)];bias-=m["learning_rate"]*sum(errors)/n
    require(all(close(a,z) for a,z in zip(weights,m["weights"])) and close(bias,m["bias"]),"retrained coefficients mismatch")
    def score(r):
        x=[(meds[i] if v is None else v) for i,v in enumerate(r["features"])]
        return logistic(m["bias"]+sum(w*(v-means[i])/scales[i] for i,(w,v) in enumerate(zip(m["weights"],x))))
    val=[(r["label"],score(r)) for r in parts["validation"]]
    def f1(t):
        tp=sum(y==1 and s>=t for y,s in val);fp=sum(y==0 and s>=t for y,s in val);fn=sum(y==1 and s<t for y,s in val)
        return 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else 0
    require(art["threshold"]==max((i/20 for i in range(2,19)),key=lambda t:(f1(t),t)),"validation threshold")
    requests={r["request"]["row_id"]:r for r in http["records"]};records={r["row_id"]:r for r in b["evaluation"]["records"]}
    require(len(requests)==len(http["records"])==len(records)==120,"inference coverage")
    for r in parts["test"]:
        q=requests[r["row_id"]];s=score(r);o=q["response"];rec=records[r["row_id"]]
        require(q["http_status"]==200 and q["request"]["model_sha256"]==pipeline and q["request"]["features"]==dict(zip(names,r["features"])) and o["model_sha256"]==pipeline and o["row_id"]==r["row_id"],"HTTP lineage")
        require(close(o["probability"],s) and close(rec["probability"],s) and o["prediction"]==rec["prediction"]==int(s>=art["threshold"]) and rec["label"]==r["label"],"inference score drift")
    require(len(qc["records"])==13 and all(x["training_rejected"] and x["expected_code"] in {e["code"] for e in x["errors"]} for x in qc["records"]),"quality control evidence")
    return {"schema":"tf-ml-independent-reproduction-v1","tested_sha":sha,"rows":720,"groups":dict(Counter(groups.values())),
        "split_counts":{k:len(v) for k,v in parts.items()},"null_counts":{k:nulls[k] for k in names},"pipeline_sha256":pipeline,
        "artifact_sha256":http["artifact_sha256"],"independent_retraining":True,"epochs":m["epochs"],"validation_threshold":art["threshold"],
        "http_predictions_checked":120,"quality_controls_rejected":13,"scope":"PUBLIC_SYNTHETIC_LOCAL_ASGI","release_eligible":False}
if __name__=="__main__":
    d=Path(sys.argv[1]);r=review(d);(d/"ml-independent-reproduction.json").write_text(json.dumps(r,indent=2,sort_keys=True)+"\n");print(json.dumps(r,sort_keys=True))
