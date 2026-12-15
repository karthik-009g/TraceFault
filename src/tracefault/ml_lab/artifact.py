"""Strict, digest-pinned local inference artifact; no pickle or executable payload."""
import json,re,math
from dataclasses import asdict
from hashlib import sha256
from tracefault.ml_lab.data import canonical,FEATURES
from tracefault.ml_lab.model import Model,Pipeline,VERSION,THRESHOLDS

def require(ok,msg):
    if not ok:raise ValueError(msg)
def hash_value(x):
    return type(x) is str and re.fullmatch(r"[0-9a-f]{64}",x) is not None
def unique(pairs):
    result={}
    for k,v in pairs:
        require(k not in result,"duplicate artifact key")
        result[k]=v
    return result
def export(pipeline):
    require(isinstance(pipeline,Pipeline),"typed pipeline required")
    return canonical({"schema":"tf-ml-inference-artifact-v1","model":asdict(pipeline.model),
        "validation_sha256":pipeline.validation_sha256,"threshold":pipeline.threshold,
        "calibration_rule":pipeline.calibration_rule,"pipeline_sha256":pipeline.sha256})
def load(raw,*,expected_sha256,expected_pipeline_sha256):
    require(hash_value(expected_sha256) and hash_value(expected_pipeline_sha256),"explicit digest pins required")
    require(type(raw) is bytes and 0<len(raw)<=65536 and sha256(raw).hexdigest()==expected_sha256,"artifact digest or size")
    try:
        obj=json.loads(raw,object_pairs_hook=unique,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
        require(canonical(obj)==raw,"noncanonical artifact")
        require(type(obj) is dict and set(obj)=={"schema","model","validation_sha256","threshold","calibration_rule","pipeline_sha256"} and obj["schema"]=="tf-ml-inference-artifact-v1","artifact schema")
        m=obj["model"]
        require(type(m) is dict and set(m)=={"version","feature_order","train_sha256","medians","means","scales","weights","bias","epochs","learning_rate","l2"},"model schema")
        require(m["version"]==VERSION and m["feature_order"]==list(FEATURES) and hash_value(m["train_sha256"]) and hash_value(obj["validation_sha256"]),"model lineage")
        require(type(m["epochs"]) is int and 1<=m["epochs"]<=1000,"epoch bounds")
        for k in ("bias","learning_rate","l2"):
            require(type(m[k]) in (float,int) and math.isfinite(m[k]),"invalid numeric field")
        require(0<m["learning_rate"]<=1 and 0<=m["l2"]<=1,"training configuration")
        require(type(obj["threshold"]) in (int,float) and obj["threshold"] in THRESHOLDS and obj["calibration_rule"]=="validation_f1_then_largest_threshold","threshold contract")
        for k in ("feature_order","medians","means","scales","weights"):
            require(type(m[k]) is list,"array field required");m[k]=tuple(m[k])
        pipeline=Pipeline(Model(**m),obj["validation_sha256"],obj["threshold"],obj["calibration_rule"])
        require(pipeline.sha256==obj["pipeline_sha256"]==expected_pipeline_sha256,"pipeline digest mismatch")
        return pipeline
    except (TypeError,KeyError,OverflowError,RecursionError) as e:raise ValueError("malformed artifact") from e
