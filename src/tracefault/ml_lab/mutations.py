"""TF056/057 provisional ML fault taxonomy and reproducible local benchmark.

Rejected data contracts are separately recorded; only independently observed
inference counterexamples enter the valid-fault denominator. A changed score
does not imply reduced accuracy. No production or independently hidden claim.
"""
from collections import Counter
from dataclasses import asdict,replace
from datetime import timedelta
from math import exp,isclose,fsum
from tracefault.ml_lab.data import FEATURES,day,digest,quality,split
from tracefault.ml_lab.model import fit
from tracefault.ml_lab.metrics import metrics
from tracefault.core.contracts import MutationValidity
from tracefault.faults.registry import Choice,Context,Domain,Operator,OperatorSpec,Registry,Recovery,Risk,Stage
from tracefault.faults.witness import Observation,Outcome,Probe,classify

VERSION="1.0.0"
TAXONOMY="ml-provisional-v1"
FAMILIES=(
 ("ML01","schema-truncation"),("ML02","required-null"),("ML03","duplicate-row"),
 ("ML04","orphan-account"),("ML05","future-feature"),
 ("ML06","swap-features"),("ML07","zero-support"),("ML08","wrong-imputation"),
 ("ML09","omit-scaling"),("ML10","invert-support-weight"),("ML11","bias-drift"),
 ("ML12","invert-positive-class"),("ML13","wrong-threshold"),("ML14","constant-score"),
 ("ML15","stale-feature-snapshot"),
)
QUALITY_FAMILIES={f for f,_ in FAMILIES[:5]}
EPSILON=1e-12

def registry():
    ops=[]
    for family,variant in (*FAMILIES,("ML-CONTROL","equivalent-input")):
        stage=Stage.PREPARE if family in QUALITY_FAMILIES else Stage.EXECUTE
        spec=OperatorSpec(family,VERSION,Domain.DATA_ML,stage,Risk.SEMANTIC,Recovery.RESTORE_EXACT_INPUT,
                          TAXONOMY,"Frozen synthetic data and model",variant)
        def choices(c,v=variant):
            return (Choice(v,v),) if c.before=="healthy" else ()
        ops.append(Operator(spec,choices))
    return Registry(ops)

def corrupt_dataset(dataset,row,variant):
    if variant=="duplicate-row":
        return replace(dataset,rows=dataset.rows+(row,)),"DUPLICATE_ROW"
    if variant=="schema-truncation":
        mutated=replace(row,features=row.features[:-1]);code="FEATURE_SCHEMA"
    elif variant=="required-null":
        mutated=replace(row,features=(None,*row.features[1:]));code="NULL_NOT_ALLOWED:tenure_months"
    elif variant=="orphan-account":
        mutated=replace(row,account_id="account-999");code="REFERENTIAL_INTEGRITY"
    elif variant=="future-feature":
        mutated=replace(row,features_available_at=(day(row.observed_at)+timedelta(days=1)).isoformat());code="FUTURE_FEATURE"
    else:raise ValueError("unknown data fault")
    return replace(dataset,rows=tuple(mutated if x.row_id==row.row_id else x for x in dataset.rows)),code

def data_witness(original,candidate,row,variant):
    found=[r for r in candidate.rows if r.row_id==row.row_id]
    if variant=="duplicate-row":return len(found)==2 and found[0]==found[1]
    if len(found)!=1:return False
    r=found[0]
    if variant=="schema-truncation":return len(r.features)!=len(FEATURES)
    if variant=="required-null":return r.features[0] is None
    if variant=="orphan-account":return r.account_id not in {a.account_id for a in original.accounts}
    if variant=="future-feature":return day(r.features_available_at)>day(r.observed_at)
    return False

def expected_score(pipeline,row):
    # Independent mathematical reference, not model.predict or Pipeline.predict.
    m=pipeline.model
    x=[(m.medians[i] if v is None else v) for i,v in enumerate(row.features)]
    z=m.bias+sum(m.weights[i]*(v-m.means[i])/m.scales[i] for i,v in enumerate(x))
    probability=1/(1+exp(-z)) if z>=0 else exp(z)/(1+exp(z))
    return {"probability":probability,"prediction":int(probability>=pipeline.threshold)}

def equivalent(expected,actual):
    return (isclose(expected["probability"],actual["probability"],abs_tol=EPSILON,rel_tol=EPSILON)
            and expected["prediction"]==actual["prediction"])

def execute(pipeline,row,variant,prior=None):
    features=row.features
    m=pipeline.model
    active=pipeline
    if variant=="swap-features":
        if features[1] is None:return None
        features=(features[1],features[0],*features[2:])
    elif variant=="zero-support":
        features=(*features[:2],0,*features[3:])
    elif variant=="wrong-imputation":
        if features[1] is not None and features[4] is not None:return None
        active=replace(pipeline,model=replace(m,medians=tuple(0. if i in (1,4) else v for i,v in enumerate(m.medians))))
    elif variant=="omit-scaling":
        active=replace(pipeline,model=replace(m,means=(0.,)*len(FEATURES),scales=(1.,)*len(FEATURES)))
    elif variant=="invert-support-weight":
        active=replace(pipeline,model=replace(m,weights=(*m.weights[:2],-m.weights[2],*m.weights[3:])))
    elif variant=="bias-drift":
        active=replace(pipeline,model=replace(m,bias=m.bias+1.25))
    elif variant=="wrong-threshold":
        active=replace(pipeline,threshold=.5)
    elif variant=="stale-feature-snapshot":
        if prior is None:return None
        features=prior.features
    elif variant not in ("healthy","equivalent-input","invert-positive-class","constant-score"):
        raise ValueError("unknown inference fault")
    if variant=="equivalent-input":
        # Dict insertion order differs; inference is reconstructed by names.
        fields=dict(reversed(tuple(zip(FEATURES,features,strict=True))))
        features=tuple(fields[k] for k in FEATURES)
    out=active.predict(features)
    score=out["probability"]
    if variant=="invert-positive-class":score=1-score
    if variant=="constant-score":score=.5
    return {"probability":score,"prediction":int(score>=active.threshold),"threshold":active.threshold,
            "model_sha256":active.sha256,"features":features}

def campaign(dataset,pipeline):
    parts=split(dataset);test=parts["test"];reg=registry();records=[];seen=set()
    previous={}
    last={}
    for r in sorted(test,key=lambda x:(x.account_id,x.observed_at)):
        previous[r.row_id]=last.get(r.account_id);last[r.account_id]=r
    protected=dataset.sha256
    env_base=digest([protected,pipeline.sha256])
    healthy_quality=quality(dataset)
    for family,variant in (*FAMILIES,("ML-CONTROL","equivalent-input")):
        invalid=family in QUALITY_FAMILIES;control=family=="ML-CONTROL"
        stage=Stage.PREPARE if invalid else Stage.EXECUTE
        accepted=0;target=4 if invalid else 30 if control else 6
        for row in test:
            plan=reg.plan(family,VERSION,Context(Domain.DATA_ML,stage,row.row_id,"healthy",20261214))
            environment=digest([env_base,row.payload()])
            if invalid:
                corrupted,code=corrupt_dataset(dataset,row,variant)
                if not data_witness(dataset,corrupted,row,variant):raise ValueError("invalid mutation witness")
                q=quality(corrupted)
                try:fit(corrupted)
                except ValueError:rejected=True
                else:rejected=False
                if q["status"]!="FAIL" or code not in {x["code"] for x in q["errors"]} or not rejected:
                    raise ValueError("quality gate failed to reject witnessed defect")
                base={"quality":healthy_quality,"dataset_sha256":protected}
                candidate={"quality":q,"dataset_sha256":corrupted.sha256,"expected_error":code,
                           "training_rejected":rejected}
                expected={"contract_satisfied":True}
                baseline_observation=Observation(input_sha256=plan.before_sha256,environment_sha256=environment,
                    evidence_sha256=digest([plan.plan_id,True,base]),state_before_sha256=protected,
                    state_after_sha256=dataset.sha256,outcome=Outcome.COMPLETED,result_sha256=digest(expected))
                candidate_observation=Observation(input_sha256=plan.after_sha256,environment_sha256=environment,
                    evidence_sha256=digest([plan.plan_id,False,candidate]),state_before_sha256=protected,
                    state_after_sha256=dataset.sha256,outcome=Outcome.REJECTED,error_code=code)
                evaluation={"verdict":"NOT_EVALUATED","quality_rejected":True,"error_code":code}
                key=digest([family,row.row_id,corrupted.sha256])
            else:
                base=execute(pipeline,row,"healthy");candidate=execute(pipeline,row,variant,previous[row.row_id])
                if candidate is None:
                    records.append({"family":family,"row_id":row.row_id,"classification":"PRECONDITION_NOT_MET","qualifies":False})
                    continue
                expected={"contract_satisfied":True}
                truth=expected_score(pipeline,row)
                if not equivalent(truth,base):raise ValueError("baseline mathematical reference disagreement")
                correct=equivalent(truth,candidate)
                baseline_observation=Observation(input_sha256=plan.before_sha256,environment_sha256=environment,
                    evidence_sha256=digest([plan.plan_id,True,base,truth]),state_before_sha256=protected,
                    state_after_sha256=dataset.sha256,outcome=Outcome.COMPLETED,result_sha256=digest(expected))
                candidate_observation=Observation(input_sha256=plan.after_sha256,environment_sha256=environment,
                    evidence_sha256=digest([plan.plan_id,False,candidate,truth]),state_before_sha256=protected,
                    state_after_sha256=dataset.sha256,outcome=Outcome.COMPLETED,
                    result_sha256=digest({"contract_satisfied":correct}))
                # Oracle under test uses frozen reference pipeline, not the independent math implementation.
                evaluation={"verdict":"PASS" if equivalent(base,candidate) else "FAIL",
                            "score_delta":candidate["probability"]-base["probability"],
                            "class_changed":candidate["prediction"]!=base["prediction"],
                            "baseline_correct":base["prediction"]==row.label,
                            "candidate_correct":candidate["prediction"]==row.label}
                key=digest([row.row_id,round(candidate["probability"],12),candidate["prediction"]])
            probe=Probe(scope=row.row_id,expected_result_sha256=digest(expected),
                        baseline=baseline_observation,candidate=candidate_observation)
            witness=classify(plan,(probe,),required_scopes=(row.row_id,),observer_version="ml-independent-contract-v1",
                             scoped_equivalent_control=control)
            if reg.recover(plan,"healthy",plan.after)!="healthy" or dataset.sha256!=protected:
                raise ValueError("recovery or original data drift")
            qualifies=key not in seen and (witness.validity==MutationValidity.UNREACHABLE_INVALID if invalid else
                       witness.validity==MutationValidity.EQUIVALENT if control else witness.known_bad)
            if qualifies:seen.add(key);accepted+=1
            records.append({"family":family,"row_id":row.row_id,"row":row.payload(),"plan":asdict(plan),
                "canonical_id":key,"classification":witness.validity.value,"qualifies":qualifies,
                "control":control,"invalid_data":invalid,"baseline":base,"candidate":candidate,
                "probe":probe.model_dump(mode="json"),"witness":asdict(witness),"evaluation":evaluation})
            if accepted==target:break
        if accepted!=target:raise ValueError("insufficient witnessed cases for "+family)
    eligible=[r for r in records if r.get("qualifies")]
    valid=[r for r in eligible if not r["control"] and not r["invalid_data"]]
    controls=[r for r in eligible if r["control"]]
    invalid=[r for r in eligible if r["invalid_data"]]
    return {"schema":"tf-ml-campaign-v1","taxonomy":TAXONOMY,"dataset_sha256":protected,
        "pipeline_sha256":pipeline.sha256,"records":records,"valid_faults":len(valid),
        "invalid_data_controls":len(invalid),"controls":len(controls),"families":dict(Counter(r["family"] for r in eligible)),
        "classifications":dict(Counter(r["classification"] for r in records)),
        "detected":sum(r["evaluation"]["verdict"]=="FAIL" for r in valid),
        "control_passes":sum(r["evaluation"]["verdict"]=="PASS" for r in controls),
        "invalid_rejected":sum(r["evaluation"]["quality_rejected"] for r in invalid),
        "source_unchanged":dataset.sha256==protected,"release_eligible":False}

def compare_heldout(dataset,pipeline):
    # Candidate chosen by specification, not selected after evaluating test rows.
    # The label-polarity bug is intentionally planted; no model tuning on test.
    rows=split(dataset)["test"]
    records=[]
    for r in rows:
        a=execute(pipeline,r,"healthy");b=execute(pipeline,r,"invert-positive-class")
        if not equivalent(expected_score(pipeline,r),a):raise ValueError("reference drift")
        records.append({"row_id":r.row_id,"account_id":r.account_id,"label":r.label,
                        "baseline":a,"candidate":b})
    ys=[r["label"] for r in records]
    baseline=metrics(ys,[r["baseline"]["probability"] for r in records],pipeline.threshold)
    candidate=metrics(ys,[r["candidate"]["probability"] for r in records],pipeline.threshold)
    cells=Counter()
    for r in records:
        a=r["baseline"]["prediction"]==r["label"];b=r["candidate"]["prediction"]==r["label"]
        cells["both_correct" if a and b else "baseline_only" if a else "candidate_only" if b else "both_wrong"]+=1
    return {"schema":"tf-ml-paired-v1","candidate":"ML12_PREDECLARED_LABEL_POLARITY_FAULT",
        "dataset_sha256":dataset.sha256,"pipeline_sha256":pipeline.sha256,
        "baseline":baseline,"candidate_metrics":candidate,"paired_correctness":dict(cells),
        "accuracy_difference":candidate["accuracy"]-baseline["accuracy"],
        "roc_auc_difference":candidate["roc_auc"]-baseline["roc_auc"],
        "records":records,"scope":"PUBLIC_SYNTHETIC_TEMPORAL_GROUP_TEST",
        "statistical_inference":"NOT_CLAIMED","release_eligible":False}
