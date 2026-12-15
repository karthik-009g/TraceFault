"""Independent standard-library review of TF055–057 raw ML evidence."""
import json,math,hashlib,sys
from collections import Counter,defaultdict
from copy import deepcopy
from datetime import date,timedelta
from random import Random
from pathlib import Path

def require(ok,msg):
    if not ok:raise ValueError(msg)
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def same(a,b):
    if isinstance(a,dict):return isinstance(b,dict) and a.keys()==b.keys() and all(same(v,b[k]) for k,v in a.items())
    if isinstance(a,list):return isinstance(b,list) and len(a)==len(b) and all(same(x,y) for x,y in zip(a,b))
    if type(a) in (int,float) and type(b) in (int,float):return math.isclose(a,b,rel_tol=1e-12,abs_tol=1e-12)
    return a==b
def ratio(a,b):return a/b if b else None
def quantile(xs,q):return sorted(xs)[math.ceil(q*len(xs))-1]
def summarize(rows,t):
    ys=[y for y,p in rows];ps=[p for y,p in rows];n=len(ys);pos=sum(ys);neg=n-pos
    require(n and all(type(y) is int and y in (0,1) for y in ys) and all(type(p) in (int,float) and math.isfinite(p) and 0<=p<=1 for p in ps),"invalid score rows")
    counts=Counter(("TP" if y else "FP") if p>=t else ("FN" if y else "TN") for y,p in rows)
    tp,fp,fn,tn=[counts[k] for k in ("TP","FP","FN","TN")]
    # Pairwise ranking instead of implementation's grouped cumulative wins.
    wins=sum((a>b)+0.5*(a==b) for y,a in rows if y for z,b in rows if not z)
    ap=0.
    for s in sorted(set(ps),reverse=True):
        new=sum(y for y,p in rows if p==s)
        above=[y for y,p in rows if p>=s]
        if pos:ap+=new/pos*sum(above)/len(above)
    bins=[]
    for i in range(10):
        z=[(y,p) for y,p in rows if min(9,int(p*10))==i]
        bins.append({"bin":i,"count":len(z),"mean_score":ratio(sum(p for y,p in z),len(z)),"positive_rate":ratio(sum(y for y,p in z),len(z))})
    return {"rows":n,"positive":pos,"negative":neg,"positive_class":1,"threshold":t,
        "confusion":dict(TP=tp,FP=fp,FN=fn,TN=tn),"accuracy":(tp+tn)/n,"precision":ratio(tp,tp+fp),
        "recall":ratio(tp,pos),"specificity":ratio(tn,neg),"f1":ratio(2*tp,2*tp+fp+fn),
        "roc_auc":ratio(wins,pos*neg),"average_precision":ap if pos else None,
        "brier":sum((p-y)**2 for y,p in rows)/n,
        "ece_10":sum(b["count"]/n*abs(b["mean_score"]-b["positive_rate"]) for b in bins if b["count"]),"calibration":bins}
def predict(model,features):
    x=[model["medians"][i] if v is None else v for i,v in enumerate(features)]
    z=model["bias"]+sum(model["weights"][i]*(v-model["means"][i])/model["scales"][i] for i,v in enumerate(x))
    return 1/(1+math.exp(-z)) if z>=0 else math.exp(z)/(1+math.exp(z))
FAMILIES=["schema-truncation","required-null","duplicate-row","orphan-account","future-feature",
    "swap-features","zero-support","wrong-imputation","omit-scaling","invert-support-weight","bias-drift",
    "invert-positive-class","wrong-threshold","constant-score","stale-feature-snapshot"]
def mutated(data,row,variant):
    d=deepcopy(data);r=next(x for x in d["rows"] if x["row_id"]==row["row_id"])
    if variant=="schema-truncation":r["features"]=r["features"][:-1];code="FEATURE_SCHEMA"
    elif variant=="required-null":r["features"][0]=None;code="NULL_NOT_ALLOWED:tenure_months"
    elif variant=="duplicate-row":d["rows"].append(deepcopy(r));code="DUPLICATE_ROW"
    elif variant=="orphan-account":r["account_id"]="account-999";code="REFERENTIAL_INTEGRITY"
    elif variant=="future-feature":r["features_available_at"]=(date.fromisoformat(r["observed_at"])+timedelta(days=1)).isoformat();code="FUTURE_FEATURE"
    else:raise ValueError("unknown data mutation")
    return digest(d),code
def inference(art,row,variant,prior):
    m=deepcopy(art["model"]);f=list(row["features"]);t=art["threshold"]
    if variant=="swap-features":
        if f[1] is None:return None
        f[0],f[1]=f[1],f[0]
    elif variant=="zero-support":f[2]=0
    elif variant=="wrong-imputation":
        if f[1] is not None and f[4] is not None:return None
        m["medians"][1]=m["medians"][4]=0.
    elif variant=="omit-scaling":m["means"]=[0.]*5;m["scales"]=[1.]*5
    elif variant=="invert-support-weight":m["weights"][2]*=-1
    elif variant=="bias-drift":m["bias"]+=1.25
    elif variant=="wrong-threshold":t=.5
    elif variant=="stale-feature-snapshot":
        if prior is None:return None
        f=prior["features"]
    elif variant not in ("healthy","equivalent-input","invert-positive-class","constant-score"):raise ValueError("unknown inference mutation")
    s=predict(m,f)
    if variant=="invert-positive-class":s=1-s
    if variant=="constant-score":s=.5
    return {"probability":s,"prediction":int(s>=t),"threshold":t,"features":f,
        "model_sha256":digest({"model":m,"validation_sha256":art["validation_sha256"],"threshold":t,"calibration_rule":art["calibration_rule"]})}
def review(d):
    def read(n):return json.loads((d/n).read_bytes())
    data=read("ml-dataset.json");b=read("ml-benchmark.json");art=read("ml-inference-artifact.json");c=read("ml-mutation-campaign.json");p=read("ml-paired-benchmark.json")
    sha=(d/"tested-sha.txt").read_text().strip()
    require(b["tested_sha"]==c["tested_sha"]==p["tested_sha"]==sha,"mixed revisions")
    dh=digest(data);mh=art["pipeline_sha256"];t=art["threshold"]
    require(dh==b["dataset_sha256"]==c["dataset_sha256"]==p["dataset_sha256"] and mh==c["pipeline_sha256"]==p["pipeline_sha256"]==b["evaluation"]["model_sha256"],"input lineage")
    require(digest({k:art[k] for k in ("model","validation_sha256","threshold","calibration_rule")})==mh,"artifact lineage")
    require(not any(x["release_eligible"] for x in (b["evaluation"],c,p)),"false release claim")
    train=[x for x in data["rows"] if x["observed_at"]<"2025-01-01"]
    test={x["row_id"]:x for x in data["rows"] if x["observed_at"]>="2026-01-01"}
    accounts={a["account_id"]:a for a in data["accounts"]};records=b["evaluation"]["records"]
    require(len(records)==len(test)==120 and {r["row_id"] for r in records}==set(test),"test coverage")
    for r in records:
        x=test[r["row_id"]];a=accounts[x["account_id"]]
        require(r["account_id"]==x["account_id"] and r["label"]==x["label"] and r["region"]==a["region"] and r["segment"]==a["segment"] and same(r["probability"],predict(art["model"],x["features"])) and r["prediction"]==int(r["probability"]>=t) and type(r["latency_ns"]) is int and r["latency_ns"]>=0,"score, slice or latency lineage")
    def summary(rs):return summarize([(r["label"],r["probability"]) for r in rs],t)
    overall=summary(records);require(same(overall,b["evaluation"]["overall"]),"overall metrics")
    slices={field:{v:summary([r for r in records if r[field]==v]) for v in sorted({r[field] for r in records})} for field in ("region","segment")}
    require(same(slices,b["evaluation"]["slices"]),"slice metrics")
    latency=[r["latency_ns"] for r in records];lat={"p50":quantile(latency,.5),"p95":quantile(latency,.95),"observed":len(latency)}
    require(lat==b["evaluation"]["latency_ns"],"latency quantile")
    drift={}
    for i,name in enumerate(data["feature_order"]):
        a=[r["features"][i] for r in train if r["features"][i] is not None];z=[r["features"][i] for r in test.values() if r["features"][i] is not None]
        ma=sum(a)/len(a);mz=sum(z)/len(z);sd=math.sqrt(sum((v-ma)**2 for v in a)/len(a))
        drift[name]={"train_mean":ma,"test_mean":mz,"standardized_mean_difference":(mz-ma)/sd if sd else None,"train_missing_rate":1-len(a)/len(train),"test_missing_rate":1-len(z)/len(test)}
    require(same(drift,b["drift"]),"drift metrics")
    clusters=defaultdict(list)
    for r in records:clusters[r["account_id"]].append(int(r["prediction"]==r["label"]))
    rng=Random(20261214);keys=sorted(clusters);values=[]
    for _ in range(500):
        sample=[v for _ in keys for v in clusters[rng.choice(keys)]];values.append(sum(sample)/len(sample))
    interval=[quantile(values,.025),quantile(values,.975)]
    require(b["evaluation"]["accuracy_interval"]=={"status":"CONDITIONAL_SYNTHETIC_CLUSTER_BOOTSTRAP","interval":interval,"clusters":10,"resamples":500,"seed":20261214,"confidence_level":.95},"bootstrap mismatch")
    previous={};last={}
    for row in sorted(test.values(),key=lambda x:(x["account_id"],x["observed_at"])):
        previous[row["row_id"]]=last.get(row["account_id"]);last[row["account_id"]]=row
    counts=Counter();families=Counter();selected=set();directions=Counter();attempts=0;verified_witnesses=0
    for r in c["records"]:
        family=r["family"];row=test[r["row_id"]];rid=row["row_id"];control=family=="ML-CONTROL"
        variant="equivalent-input" if control else FAMILIES[int(family[2:])-1]
        invalid=not control and int(family[2:])<=5
        counts[r["classification"]]+=1;attempts+=1
        if r["classification"]=="PRECONDITION_NOT_MET":
            require(not r["qualifies"] and not invalid and inference(art,row,variant,previous[rid]) is None,"false precondition exclusion");continue
        require(r["row"]==row and r["control"]==control and r["invalid_data"]==invalid,"mutation row binding")
        plan=r["plan"];probe=r["probe"];w=r["witness"]
        require(plan["case_id"]==probe["scope"]==rid and plan["spec"]["operator_id"]==family and plan["variant"]==variant and probe["allowed_effects"]==[],"plan scope")
        env=digest([digest([dh,mh]),row]);truth=digest({"contract_satisfied":True})
        require(probe["expected_result_sha256"]==truth,"expected result")
        for kind in ("baseline","candidate"):
            o=probe[kind];require(o["environment_sha256"]==env and o["state_before_sha256"]==o["state_after_sha256"]==dh and not o["effects"] and o["input_sha256"]==plan["before_sha256" if kind=="baseline" else "after_sha256"],"observation lineage")
        require(probe["baseline"]["outcome"]=="COMPLETED" and probe["baseline"]["result_sha256"]==truth and probe["baseline"]["error_code"] is None,"baseline witness")
        if invalid:
            corrupt,code=mutated(data,row,variant);a=r["candidate"]
            require(a["dataset_sha256"]==corrupt and a["expected_error"]==code and a["training_rejected"] is True and a["quality"]["status"]=="FAIL" and code in {x["code"] for x in a["quality"]["errors"]},"invalid data witness")
            require(r["baseline"]=={"quality":b["quality"],"dataset_sha256":dh} and r["evaluation"]=={"verdict":"NOT_EVALUATED","quality_rejected":True,"error_code":code},"invalid classification")
            require(probe["candidate"]["outcome"]=="REJECTED" and probe["candidate"]["result_sha256"] is None and probe["candidate"]["error_code"]==code,"invalid observation")
            for kind in ("baseline","candidate"):require(probe[kind]["evidence_sha256"]==digest([plan["plan_id"],kind=="baseline",r[kind]]),"invalid evidence digest")
            cl,basis="UNREACHABLE/INVALID","ALL_PROBES_REJECTED";key=digest([family,rid,corrupt]);different=False
        else:
            a,z=r["baseline"],r["candidate"]
            require(same(a,inference(art,row,"healthy",previous[rid])) and same(z,inference(art,row,variant,previous[rid])),"mutation inference mismatch")
            # Compare frozen mathematical truth, not task accuracy.
            s=predict(art["model"],row["features"]);prediction=int(s>=t)
            different=not (same(s,z["probability"]) and prediction==z["prediction"])
            cl,basis=("VALID_NON_EQUIVALENT","COUNTEREXAMPLE") if different else ("EQUIVALENT","DECLARED_SCOPED_CONTROL") if control else ("INCONCLUSIVE","NO_DISCRIMINATING_WITNESS")
            require(probe["candidate"]["outcome"]=="COMPLETED" and probe["candidate"]["result_sha256"]==digest({"contract_satisfied":not different}) and probe["candidate"]["error_code"] is None,"candidate result")
            expected={"probability":s,"prediction":prediction}
            for kind in ("baseline","candidate"):require(probe[kind]["evidence_sha256"]==digest([plan["plan_id"],kind=="baseline",r[kind],expected]),"score evidence digest")
            e={"verdict":"FAIL" if different else "PASS","score_delta":z["probability"]-a["probability"],"class_changed":z["prediction"]!=a["prediction"],"baseline_correct":a["prediction"]==row["label"],"candidate_correct":z["prediction"]==row["label"]}
            require(same(e,r["evaluation"]),"mutation false PASS or wrong metric")
            key=digest([rid,round(z["probability"],12),z["prediction"]])
            if r["qualifies"] and not control:
                directions["degraded" if e["baseline_correct"] and not e["candidate_correct"] else "improved" if e["candidate_correct"] and not e["baseline_correct"] else "unchanged_correctness"]+=1
        material={"plan_id":plan["plan_id"],"observer_version":w["observer_version"],"required_scopes":[rid],"scoped_equivalent_control":control,"probes":[probe],"validity":cl,"basis":basis}
        require(r["classification"]==w["validity"]==cl and w["basis"]==basis and w["scopes"]==[rid] and w["counterexample_scopes"]==([rid] if different else []) and not w["forbidden_effects"] and w["witness_sha256"]==digest(material),"witness classification/hash")
        require(r["canonical_id"]==key,"counting identity");verified_witnesses+=1
        qualifies=key not in selected and cl==("UNREACHABLE/INVALID" if invalid else "EQUIVALENT" if control else "VALID_NON_EQUIVALENT")
        require(r["qualifies"]==qualifies,"eligibility drift")
        if qualifies:selected.add(key);families[family]+=1
    require(dict(counts)==c["classifications"] and dict(families)==c["families"] and len(selected)==110,"campaign counts")
    require(c["valid_faults"]==c["detected"]==60 and c["controls"]==c["control_passes"]==30 and c["invalid_data_controls"]==c["invalid_rejected"]==20 and c["source_unchanged"] is True,"campaign summary")
    require(p["candidate"]=="ML12_PREDECLARED_LABEL_POLARITY_FAULT" and len(p["records"])==120 and {r["row_id"] for r in p["records"]}==set(test),"paired protocol")
    pairs=Counter();paired={}
    for r in p["records"]:
        x=test[r["row_id"]];a,z=r["baseline"],r["candidate"]
        require(r["label"]==x["label"] and r["account_id"]==x["account_id"] and same(a,inference(art,x,"healthy",None)) and same(z,inference(art,x,"invert-positive-class",None)),"paired outputs")
        good=a["prediction"]==x["label"];new=z["prediction"]==x["label"]
        pairs["both_correct" if good and new else "baseline_only" if good else "candidate_only" if new else "both_wrong"]+=1
    for kind in ("baseline","candidate"):
        paired[kind]=summarize([(r["label"],r[kind]["probability"]) for r in p["records"]],t)
    require(same(paired["baseline"],overall) and same(paired["baseline"],p["baseline"]) and same(paired["candidate"],p["candidate_metrics"]) and dict(pairs)==p["paired_correctness"],"paired metrics")
    da=paired["candidate"]["accuracy"]-overall["accuracy"];du=paired["candidate"]["roc_auc"]-overall["roc_auc"]
    require(same(da,p["accuracy_difference"]) and same(du,p["roc_auc_difference"]),"paired delta")
    return {"schema":"tf-ml-independent-metrics-review-v1","tested_sha":sha,"test_rows":120,"baseline":overall,"candidate":paired["candidate"],"slice_counts":{k:{v:m["rows"] for v,m in a.items()} for k,a in slices.items()},"drift":drift,"latency_ns":lat,"conditional_accuracy_interval":interval,
        "mutation_attempts":attempts,"witnesses_verified":verified_witnesses,"classification_counts":dict(counts),"eligible_families":dict(families),"fault_correctness_directions":dict(directions),"paired_correctness":dict(pairs),"accuracy_difference":da,"roc_auc_difference":du,
        "false_alarms":0,"invalid_data_excluded_from_fault_denominator":20,"scope":"PUBLIC_SYNTHETIC_TEMPORAL_GROUP_TEST","independent_hidden_verified":False,"release_eligible":False}
if __name__=="__main__":
    d=Path(sys.argv[1]);r=review(d);(d/"ml-independent-metrics-review.json").write_text(json.dumps(r,indent=2,sort_keys=True)+"\n");print(json.dumps({k:v for k,v in r.items() if k not in ("baseline","candidate","drift")},sort_keys=True))
