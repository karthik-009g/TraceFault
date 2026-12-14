"""TF055 measured binary metrics, calibration, slices, drift and cluster bootstrap."""
from collections import defaultdict
from math import isfinite,ceil,fsum,sqrt
from random import Random
from time import monotonic_ns
from tracefault.ml_lab.data import FEATURES

def ratio(a,b):return a/b if b else None
def percentile(values,q):
    if not values:return None
    v=sorted(values);return v[max(0,ceil(q*len(v))-1)]

def metrics(labels,scores,threshold):
    if len(labels)!=len(scores) or not labels or any(type(y) is not int or y not in (0,1) for y in labels) or any(type(p) not in (int,float) or not isfinite(p) or not 0<=p<=1 for p in scores):
        raise ValueError("bounded binary score rows required")
    if type(threshold) not in (int,float) or not 0<threshold<1:raise ValueError("invalid threshold")
    n=len(labels);pos=sum(labels);neg=n-pos
    tp=sum(y==1 and p>=threshold for y,p in zip(labels,scores,strict=True))
    fp=sum(y==0 and p>=threshold for y,p in zip(labels,scores,strict=True))
    fn=pos-tp;tn=neg-fp
    # Group exact ties so ROC and AP do not depend on row ordering.
    grouped=defaultdict(lambda:[0,0])
    for y,p in zip(labels,scores,strict=True):grouped[p][y]+=1
    negatives_seen=0;wins=0.
    for p,(n0,n1) in sorted(grouped.items()):
        wins+=n1*(negatives_seen+n0/2);negatives_seen+=n0
    ap=0.;cum0=cum1=0
    for p,(n0,n1) in sorted(grouped.items(),reverse=True):
        cum0+=n0;cum1+=n1
        if pos:ap+=(n1/pos)*(cum1/(cum1+cum0))
    bins=[[] for _ in range(10)]
    for y,p in zip(labels,scores,strict=True):bins[min(9,int(p*10))].append((y,p))
    calibration=[]
    for i,b in enumerate(bins):
        calibration.append({"bin":i,"count":len(b),"mean_score":fsum(p for _,p in b)/len(b) if b else None,
                            "positive_rate":sum(y for y,_ in b)/len(b) if b else None})
    return {"rows":n,"positive":pos,"negative":neg,"positive_class":1,"threshold":threshold,
            "confusion":{"TP":tp,"FP":fp,"FN":fn,"TN":tn},
            "accuracy":(tp+tn)/n,"precision":ratio(tp,tp+fp),"recall":ratio(tp,pos),
            "specificity":ratio(tn,neg),"f1":ratio(2*tp,2*tp+fp+fn),
            "roc_auc":ratio(wins,pos*neg),"average_precision":ap if pos else None,
            "brier":fsum((p-y)**2 for y,p in zip(labels,scores,strict=True))/n,
            "ece_10":sum(b["count"]/n*abs(b["mean_score"]-b["positive_rate"]) for b in calibration if b["count"]),
            "calibration":calibration}

def drift(train,test):
    result={}
    for j,name in enumerate(FEATURES):
        a=[r.features[j] for r in train if r.features[j] is not None]
        b=[r.features[j] for r in test if r.features[j] is not None]
        ma=fsum(a)/len(a) if a else None;mb=fsum(b)/len(b) if b else None
        sd=sqrt(fsum((x-ma)**2 for x in a)/len(a)) if a else None
        result[name]={"train_mean":ma,"test_mean":mb,"standardized_mean_difference":(mb-ma)/sd if sd and mb is not None else None,
                      "train_missing_rate":1-len(a)/len(train),"test_missing_rate":1-len(b)/len(test)}
    return result

def cluster_interval(records,*,seed=20261214,resamples=500):
    if type(seed) is not int or type(resamples) is not int or not 100<=resamples<=5000:raise ValueError("bounded bootstrap")
    clusters=defaultdict(lambda:[0,0])
    for r in records:
        c=clusters[r["account_id"]];c[0]+=int(r["label"]==r["prediction"]);c[1]+=1
    if len(clusters)<5:return {"status":"INSUFFICIENT_CLUSTERS","interval":None,"clusters":len(clusters)}
    rng=Random(seed);keys=sorted(clusters);values=[]
    for _ in range(resamples):
        good=total=0
        for _ in keys:
            g,n=clusters[rng.choice(keys)];good+=g;total+=n
        values.append(good/total)
    return {"status":"CONDITIONAL_SYNTHETIC_CLUSTER_BOOTSTRAP","interval":[percentile(values,.025),percentile(values,.975)],
            "clusters":len(keys),"resamples":resamples,"seed":seed,"confidence_level":.95}

def evaluate(pipeline,rows,accounts):
    by_id={a.account_id:a for a in accounts};records=[]
    for r in rows:
        start=monotonic_ns();out=pipeline.predict(r.features);elapsed=monotonic_ns()-start
        a=by_id[r.account_id]
        records.append({"row_id":r.row_id,"account_id":r.account_id,"region":a.region,"segment":a.segment,
                        "label":r.label,"probability":out["probability"],"prediction":out["prediction"],
                        "latency_ns":elapsed})
    def summarize(rs):return metrics([r["label"] for r in rs],[r["probability"] for r in rs],pipeline.threshold)
    slices={}
    for field in ("region","segment"):
        slices[field]={v:summarize([r for r in records if r[field]==v]) for v in sorted({r[field] for r in records})}
    latency=[r["latency_ns"] for r in records]
    return {"model_sha256":pipeline.sha256,"overall":summarize(records),"slices":slices,
            "latency_ns":{"p50":percentile(latency,.5),"p95":percentile(latency,.95),"observed":len(latency)},
            "accuracy_interval":cluster_interval(records),"records":records,
            "scope":"PUBLIC_SYNTHETIC_TEMPORAL_GROUP_TEST","release_eligible":False}
