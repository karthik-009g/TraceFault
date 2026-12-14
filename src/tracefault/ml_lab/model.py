"""TF052/053 train-only imputation/scaling, deterministic logistic regression.

The artifact binds training and validation rows, not the held-out outcomes.
No external ML dependency or stochastic optimization is required.
"""
from dataclasses import dataclass,asdict,replace
from statistics import median
from math import fsum,sqrt,isfinite
from tracefault.ml_lab.data import FEATURES,feature_errors,split_name,row_digest,sigmoid,digest,split

VERSION="logistic-gradient-v1"
THRESHOLDS=tuple(i/20 for i in range(2,19))

@dataclass(frozen=True,slots=True)
class Model:
    version:str
    feature_order:tuple
    train_sha256:str
    medians:tuple
    means:tuple
    scales:tuple
    weights:tuple
    bias:float
    epochs:int
    learning_rate:float
    l2:float
    def __post_init__(self):
        if self.version!=VERSION or self.feature_order!=FEATURES:raise ValueError("model schema")
        for values in (self.medians,self.means,self.scales,self.weights):
            if type(values) is not tuple or len(values)!=len(FEATURES) or any(type(x) not in (int,float) or not isfinite(x) for x in values):
                raise ValueError("nonfinite model")
        if any(x<=0 for x in self.scales) or not isfinite(self.bias):raise ValueError("invalid model scale")
    @property
    def sha256(self):return digest(asdict(self))
    def transform(self,features):
        if feature_errors(features):raise ValueError("inference feature contract failed")
        return tuple(((m if x is None else x)-mean)/scale
                     for x,m,mean,scale in zip(features,self.medians,self.means,self.scales,strict=True))
    def predict(self,features):
        x=self.transform(features)
        return sigmoid(self.bias+fsum(w*v for w,v in zip(self.weights,x,strict=True)))

@dataclass(frozen=True,slots=True)
class Pipeline:
    model:Model
    validation_sha256:str
    threshold:float
    calibration_rule:str="validation_f1_then_largest_threshold"
    @property
    def sha256(self):
        return digest({"model":asdict(self.model),"validation_sha256":self.validation_sha256,
                       "threshold":self.threshold,"calibration_rule":self.calibration_rule})
    def predict(self,features):
        score=self.model.predict(features)
        return {"probability":score,"positive_class":1,"prediction":int(score>=self.threshold),
                "threshold":self.threshold,"model_sha256":self.sha256}

def _require(rows,name):
    if type(rows) is not tuple or not rows or any(split_name(r.observed_at)!=name for r in rows):
        raise ValueError("wrong partition supplied")
    if len({r.row_id for r in rows})!=len(rows) or any(feature_errors(r.features) or type(r.label) is not int or r.label not in (0,1) for r in rows):
        raise ValueError("invalid partition")
    if {r.label for r in rows}!={0,1}:raise ValueError("both classes required")
    return tuple(sorted(rows,key=lambda r:r.row_id))

def train(train_rows,*,epochs=250,learning_rate=.15,l2=.01):
    rows=_require(train_rows,"train")
    if type(epochs) is not int or not 1<=epochs<=1000 or not 0<learning_rate<=1 or not 0<=l2<=1:
        raise ValueError("bounded training configuration")
    cols=list(zip(*(r.features for r in rows),strict=True))
    meds=tuple(float(median([v for v in col if v is not None])) for col in cols)
    imputed=[tuple(m if x is None else float(x) for x,m in zip(r.features,meds,strict=True)) for r in rows]
    n=len(rows)
    means=tuple(fsum(col)/n for col in zip(*imputed,strict=True))
    scales=tuple(sqrt(fsum((v-m)**2 for v in col)/n) or 1. for col,m in zip(zip(*imputed,strict=True),means,strict=True))
    design=[tuple((v-m)/s for v,m,s in zip(r,means,scales,strict=True)) for r in imputed]
    weights=[0.]*len(FEATURES);bias=0.
    ys=[r.label for r in rows]
    for _ in range(epochs):
        residual=[sigmoid(bias+fsum(w*x for w,x in zip(weights,r,strict=True)))-y for r,y in zip(design,ys,strict=True)]
        grad=[fsum(e*r[j] for e,r in zip(residual,design,strict=True))/n+l2*weights[j] for j in range(len(weights))]
        weights=[w-learning_rate*g for w,g in zip(weights,grad,strict=True)]
        bias-=learning_rate*fsum(residual)/n
    return Model(VERSION,FEATURES,row_digest(rows),meds,means,scales,tuple(weights),bias,epochs,learning_rate,l2)

def calibrate(model,validation_rows):
    rows=_require(validation_rows,"validation")
    scores=[model.predict(r.features) for r in rows]
    def f1(t):
        tp=sum(r.label==1 and p>=t for r,p in zip(rows,scores,strict=True))
        fp=sum(r.label==0 and p>=t for r,p in zip(rows,scores,strict=True))
        fn=sum(r.label==1 and p<t for r,p in zip(rows,scores,strict=True))
        return 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else 0.
    threshold=max(THRESHOLDS,key=lambda t:(f1(t),t))
    return Pipeline(model,row_digest(rows),threshold)

def fit(dataset):
    parts=split(dataset)
    return calibrate(train(parts["train"]),parts["validation"])
