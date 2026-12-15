"""TF052–054 synthetic temporal/group dataset and independent quality gates."""
from dataclasses import dataclass,asdict
from datetime import date,timedelta
from hashlib import sha256
from math import isfinite,exp
from random import Random
import json,re

VERSION="synthetic-retention-v1"
FEATURES=("tenure_months","monthly_sessions","support_tickets","late_payments","monthly_spend")
RANGES=((0,120),(0,100),(0,30),(0,12),(0,1000))
NULLABLE=(False,True,False,False,True)
TRAIN_END=date(2025,1,1)
VALIDATION_END=date(2026,1,1)

def canonical(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
def digest(v):return sha256(canonical(v)).hexdigest()
def sigmoid(z):
    if z>=0:return 1/(1+exp(-z))
    e=exp(z);return e/(1+e)
def day(value):
    if type(value) is not str:raise ValueError("date string required")
    result=date.fromisoformat(value)
    if result.isoformat()!=value:raise ValueError("noncanonical date")
    return result

@dataclass(frozen=True,slots=True)
class Account:
    account_id:str
    region:str
    segment:str

@dataclass(frozen=True,slots=True)
class Row:
    row_id:str
    account_id:str
    observed_at:str
    features_available_at:str
    label_available_at:str
    features:tuple
    label:int
    def payload(self):return asdict(self)

@dataclass(frozen=True,slots=True)
class Dataset:
    version:str
    seed:int
    accounts:tuple[Account,...]
    rows:tuple[Row,...]
    def payload(self):
        return {"schema":"tf-ml-dataset-v1","version":self.version,"seed":self.seed,
                "feature_order":FEATURES,"accounts":[asdict(x) for x in self.accounts],
                "rows":[r.payload() for r in self.rows],"provenance":"SYNTHETIC_GENERATED"}
    @property
    def sha256(self):return digest(self.payload())

def generate(seed=20261214):
    if type(seed) is not int:raise ValueError("integer seed required")
    rng=Random(seed);accounts=[];rows=[]
    for i in range(60):
        account=f"account-{i+1:03d}"
        region=("north","south","east")[i%3]
        segment=("small","large")[i%2]
        accounts.append(Account(account,region,segment))
        period=0 if i<40 else 1 if i<50 else 2
        start=date(2024+period,1,1)
        group_effect=rng.uniform(-.6,.6)
        tenure=rng.randint(2,72)
        for j in range(12):
            observed=start+timedelta(days=7*j)
            activity=max(0,min(100,round(rng.gauss(34-3*period,12),2)))
            support=max(0,min(30,int(rng.gauss(3+period*.4,2))))
            late=max(0,min(12,int(rng.gauss(1,1.2))))
            spend=max(0,min(1000,round(rng.gauss(140+(segment=="large")*60,45),2)))
            tenure_now=tenure+j//4
            # Label is a future synthetic stochastic outcome, not an input feature.
            score=-1.2-.018*tenure_now-.045*(activity-30)+.34*support+.45*late-.004*(spend-150)+group_effect
            label=int(rng.random()<sigmoid(score))
            features=(tenure_now,activity if rng.random()>.04 else None,support,late,
                      spend if rng.random()>.04 else None)
            rows.append(Row(f"{account}-{j+1:02d}",account,observed.isoformat(),observed.isoformat(),
                            (observed+timedelta(days=30)).isoformat(),features,label))
    return Dataset(VERSION,seed,tuple(accounts),tuple(rows))

def feature_errors(values):
    if type(values) is not tuple or len(values)!=len(FEATURES):return ["FEATURE_SCHEMA"]
    errors=[]
    for i,(name,x,(lo,hi),nullable) in enumerate(zip(FEATURES,values,RANGES,NULLABLE,strict=True)):
        if x is None:
            if not nullable:errors.append("NULL_NOT_ALLOWED:"+name)
        elif type(x) not in (int,float) or not isfinite(x):errors.append("FEATURE_TYPE:"+name)
        elif not lo<=x<=hi:errors.append("FEATURE_RANGE:"+name)
    return errors

def split_name(observed):
    d=day(observed)
    return "train" if d<TRAIN_END else "validation" if d<VALIDATION_END else "test"

def quality(dataset):
    if not isinstance(dataset,Dataset):raise ValueError("typed dataset required")
    errors=[];accounts={};groups={};ids=set();observations=set();nulls=[0]*len(FEATURES)
    partitions={"train":[],"validation":[],"test":[]}
    def add(code,identity):errors.append({"code":code,"identity":identity})
    if dataset.version!=VERSION or type(dataset.seed) is not int:add("VERSION","dataset")
    for a in dataset.accounts:
        if not isinstance(a,Account):add("ACCOUNT_SCHEMA","unknown");continue
        if type(a.account_id) is not str or not re.fullmatch(r"account-[0-9]{3}",a.account_id):
            add("ACCOUNT_ID","invalid");continue
        if a.account_id in accounts:add("DUPLICATE_ACCOUNT",a.account_id)
        if a.region not in ("north","south","east") or a.segment not in ("small","large"):add("ACCOUNT_CATEGORY",a.account_id)
        accounts[a.account_id]=a
    for r in dataset.rows:
        if not isinstance(r,Row):add("ROW_SCHEMA","unknown");continue
        if type(r.row_id) is not str or not re.fullmatch(r"account-[0-9]{3}-[0-9]{2}",r.row_id):
            add("ROW_ID","invalid");continue
        key=r.row_id
        if key in ids:add("DUPLICATE_ROW",key)
        ids.add(key)
        if type(r.account_id) is not str or r.account_id not in accounts:add("REFERENTIAL_INTEGRITY",key)
        if type(r.account_id) is not str or not key.startswith(r.account_id+"-"):add("JOIN_IDENTITY",key)
        if type(r.account_id) is str and type(r.observed_at) is str:
            if (r.account_id,r.observed_at) in observations:add("DUPLICATE_ACCOUNT_OBSERVATION",key)
            observations.add((r.account_id,r.observed_at))
        if type(r.label) is not int or r.label not in (0,1):add("LABEL_DOMAIN",key)
        for issue in feature_errors(r.features):add(issue,key)
        if type(r.features) is tuple and len(r.features)==len(FEATURES):
            for i,x in enumerate(r.features):nulls[i]+=int(x is None)
        try:
            d,f,l=map(day,(r.observed_at,r.features_available_at,r.label_available_at))
            if f>d:add("FUTURE_FEATURE",key)
            if l!=d+timedelta(days=30):add("LABEL_AVAILABILITY",key)
            split=split_name(r.observed_at)
            if type(r.account_id) is str and groups.setdefault(r.account_id,split)!=split:add("GROUP_SPLIT_LEAKAGE",key)
            partitions[split].append(r)
        except (ValueError,TypeError):add("DATE_SCHEMA",key)
    if not dataset.rows:add("EMPTY_DATASET","dataset")
    for i,n in enumerate(nulls):
        if dataset.rows and n/len(dataset.rows)>.2:add("NULL_RATE:"+FEATURES[i],"dataset")
    for name,rs in partitions.items():
        if not rs:add("EMPTY_SPLIT",name)
        elif {r.label for r in rs if type(r.label) is int}!={0,1}:add("MISSING_CLASS",name)
    for first,second in (("train","validation"),("validation","test")):
        a,b=partitions[first],partitions[second]
        if a and b and max(day(r.label_available_at) for r in a)>=min(day(r.observed_at) for r in b):
            add("TEMPORAL_LABEL_LEAKAGE",first+"->"+second)
    return {"status":"PASS" if not errors else "FAIL","errors":errors,
            "rows":len(dataset.rows),"accounts":len(accounts),
            "split_counts":{k:len(v) for k,v in partitions.items()},
            "null_counts":dict(zip(FEATURES,nulls,strict=True))}

def split(dataset):
    report=quality(dataset)
    if report["status"]!="PASS":raise ValueError("dataset quality gate failed")
    return {name:tuple(sorted((r for r in dataset.rows if split_name(r.observed_at)==name),key=lambda x:x.row_id))
            for name in ("train","validation","test")}

def row_digest(rows):
    return digest([r.payload() for r in rows])
