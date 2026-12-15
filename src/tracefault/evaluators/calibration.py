"""TF034 calibration controls, not evidence of independent human review.

Custodian must authenticate reviewers, keep private mapping outside developer
access, independently pin digests, and check actual score evidence bytes.
"""
from dataclasses import dataclass,asdict
from decimal import Decimal
from collections import Counter
from statistics import mean,pstdev
import re,unicodedata
from tracefault.evaluators.adequacy import digest,check_hash,Label,Truth,Decision,Prediction,Evaluator,summarize

def require(ok,msg):
    if not ok:raise ValueError(msg)
def norm(s):
    require(type(s) is str and 0<len(s.strip())<=65536,"bounded text")
    return " ".join(unicodedata.normalize("NFKC",s).casefold().split())
def ident(s):
    require(type(s) is str and re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}",s),"bounded identity")
    return s.casefold()
def score(v):
    require(type(v) is str and re.fullmatch(r"(?:0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)",v),"bounded decimal score")
    return Decimal(v)
@dataclass(frozen=True,slots=True)
class Case:
    case_id:str
    group_id:str
    split:str
    prompt:str
    expected:str
    actual:str
    def __post_init__(self):
        ident(self.case_id);ident(self.group_id)
        require(self.split in ("CALIBRATION","HOLDOUT"),"invalid split")
        for v in (self.prompt,self.expected,self.actual):norm(v)
@dataclass(frozen=True,slots=True)
class Review:
    blind_id:str
    packet_sha256:str
    reviewer_id:str
    verdict:str
    rationale:str
    def __post_init__(self):
        check_hash(self.blind_id);check_hash(self.packet_sha256);ident(self.reviewer_id)
        require(self.verdict in ("BAD","HEALTHY","INCONCLUSIVE"),"invalid verdict")
        norm(self.rationale)
@dataclass(frozen=True,slots=True)
class Repeat:
    blind_id:str
    evaluator_sha256:str
    rubric_sha256:str
    repeat_id:str
    seed:int
    status:str
    value:str|None
    evidence_sha256:str
    def __post_init__(self):
        for h in (self.blind_id,self.evaluator_sha256,self.rubric_sha256,self.evidence_sha256):check_hash(h)
        ident(self.repeat_id);require(type(self.seed) is int,"seed required")
        require(self.status in ("COMPLETED","ERROR","NOT_EVALUATED"),"invalid repeat status")
        if self.status=="COMPLETED":score(self.value)
        else:require(self.value is None,"failure cannot carry score")

def prepare(cases,*,nonce,author_id,reviewer_ids,rubric_sha256,evaluator_sha256):
    require(type(cases) is tuple and 4<=len(cases)<=1000 and all(isinstance(c,Case) for c in cases),"bounded cases")
    require(type(nonce) is bytes and len(nonce)==32,"private 32-byte nonce")
    check_hash(rubric_sha256);check_hash(evaluator_sha256)
    author=ident(author_id);reviewers=tuple(ident(x) for x in reviewer_ids)
    require(len(reviewers)==3 and len(set(reviewers))==3 and author not in reviewers,"two distinct reviewers and adjudicator required")
    require(len({ident(c.case_id) for c in cases})==len(cases),"duplicate case")
    groups={};prompts={}
    for c in cases:
        for value,seen in ((ident(c.group_id),groups),(norm(c.prompt),prompts)):
            require(seen.setdefault(value,c.split)==c.split,"cross-split leakage")
    require({c.split for c in cases}=={"CALIBRATION","HOLDOUT"},"both splits required")
    mapping={digest(["tf-blind-v1",nonce.hex(),c.case_id]):asdict(c) for c in cases}
    rows=[{"blind_id":k,**{x:v[x] for x in ("prompt","expected","actual")}} for k,v in sorted(mapping.items())]
    packet={"schema":"tf-human-blind-packet-v1","rubric_sha256":rubric_sha256,"cases":rows}
    private={"packet_sha256":digest(packet),"mapping":mapping,"author_id":author,"reviewer_ids":reviewers,
             "evaluator_sha256":evaluator_sha256,"rubric_sha256":rubric_sha256}
    return packet,private

def adjudicate(packet,private,reviews,*,expected_private_sha256,min_each=2):
    require(digest(private)==expected_private_sha256 and digest(packet)==private["packet_sha256"],"packet or mapping drift")
    expected=[{"blind_id":k,**{x:v[x] for x in ("prompt","expected","actual")}} for k,v in sorted(private["mapping"].items())]
    require(packet=={"schema":"tf-human-blind-packet-v1","rubric_sha256":private["rubric_sha256"],"cases":expected},"packet/mapping mismatch")
    require(type(min_each) is int and 2<=min_each<=100,"bounded class minimum")
    require(type(reviews) is tuple and len(reviews)<=3*len(private["mapping"]),"bounded reviews")
    r1,r2,arb=private["reviewer_ids"];by={};disagreements=0;uncertain=0;agreement=0
    for r in reviews:
        require(isinstance(r,Review) and r.packet_sha256==private["packet_sha256"] and r.blind_id in private["mapping"],"review scope mismatch")
        reviewer=ident(r.reviewer_id);require(reviewer in (r1,r2,arb),"unknown reviewer")
        slot=(r.blind_id,reviewer);require(slot not in by,"duplicate review");by[slot]=r
    labels={}
    for k,c in private["mapping"].items():
        require((k,r1) in by and (k,r2) in by,"missing independent review")
        a,b=by[k,r1],by[k,r2]
        if a.verdict==b.verdict and a.verdict!="INCONCLUSIVE":
            require((k,arb) not in by,"unnecessary adjudication")
            verdict=a.verdict;agreement+=1
        else:
            disagreements+=int(a.verdict!=b.verdict);uncertain+=int("INCONCLUSIVE" in (a.verdict,b.verdict))
            require((k,arb) in by,"missing adjudication")
            verdict=by[k,arb].verdict
        require(verdict in ("BAD","HEALTHY"),"unresolved truth")
        labels[k]={"truth":verdict,"split":c["split"],"group_id":c["group_id"],"reviews_sha256":digest([asdict(by[k,x]) for x in (r1,r2,arb) if (k,x) in by])}
    counts={s:dict(Counter(v["truth"] for v in labels.values() if v["split"]==s)) for s in ("CALIBRATION","HOLDOUT")}
    for v in counts.values():
        require(v.get("BAD",0)==v.get("HEALTHY",0) and v.get("BAD",0)>=min_each,"balanced split class minimum required")
    return {"private_sha256":expected_private_sha256,"labels":labels,"counts":counts,"agreement":agreement,
            "disagreements":disagreements,"uncertain_pairs":uncertain,"raw_reviews_sha256":digest([asdict(x) for x in reviews]),
            "reviewer_identity":"NOT_AUTHENTICATED_BY_MODULE","human_independence_verified":False}

def _repeats(private,adjudicated,repeats,split):
    keys={k for k,v in adjudicated["labels"].items() if v["split"]==split}
    require(type(repeats) is tuple and 0<len(repeats)<=20000,"bounded repeat list")
    by={k:[] for k in keys};seen=set();seeds=set()
    for r in repeats:
        require(isinstance(r,Repeat) and r.blind_id in keys,"wrong split or unknown repeat")
        require((r.evaluator_sha256,r.rubric_sha256)==(private["evaluator_sha256"],private["rubric_sha256"]),"evaluator/rubric drift")
        slot=(r.blind_id,r.repeat_id);seed_slot=(r.blind_id,r.seed)
        require(slot not in seen and seed_slot not in seeds,"duplicate repeat identity or seed")
        seen.add(slot);seeds.add(seed_slot);by[r.blind_id].append(r)
    require(all(len(v)>=3 for v in by.values()),"minimum three attempted repeats per case")
    return by

def _bind(private,adjudicated,expected_labels_sha256):
    require(digest(adjudicated)==expected_labels_sha256 and adjudicated["private_sha256"]==digest(private),"adjudicated label drift")

def _evaluate(private,adjudicated,by,threshold):
    labels=[];predictions=[];details={}
    for k,rows in sorted(by.items()):
        v=adjudicated["labels"][k]
        labels.append(Label(k,v["group_id"],"judge",Truth(v["truth"]),v["reviews_sha256"]))
        values=[score(r.value) for r in rows if r.status=="COMPLETED"]
        decision=Decision.INCONCLUSIVE if len(values)!=len(rows) else Decision.PASS if sum(values)/len(values)>=threshold else Decision.FAIL
        predictions.append(Prediction(k,decision,digest([asdict(r) for r in rows])))
        details[k]={"attempts":len(rows),"completed":len(values),"error_or_unavailable":len(rows)-len(values),
                    "mean":float(mean(values)) if values else None,"population_sd":float(pstdev(values)) if values else None,
                    "threshold_disagreement":len({v>=threshold for v in values})>1}
    e=Evaluator("calibrated-advisory-diagnostic",private["evaluator_sha256"],tuple(predictions))
    return {"metrics":summarize(tuple(labels),e),"repeat_details":details,"release_eligible":False}

def freeze_threshold(private,adjudicated,repeats,*,expected_labels_sha256,grid):
    _bind(private,adjudicated,expected_labels_sha256)
    require(type(grid) is tuple and 1<=len(grid)<=101 and len(set(grid))==len(grid),"explicit threshold grid")
    by=_repeats(private,adjudicated,repeats,"CALIBRATION")
    candidates=[]
    for x in grid:
        threshold=score(x);m=_evaluate(private,adjudicated,by,threshold)["metrics"]
        objective=(m["known_bad_detection_lower_bound"]+m["healthy_acceptance_lower_bound"])/2
        candidates.append((objective,threshold,x,m))
    _,_,x,m=max(candidates,key=lambda row:(row[0],row[1]))
    return {"schema":"tf-judge-threshold-v1","private_sha256":digest(private),"labels_sha256":expected_labels_sha256,
        "calibration_repeats_sha256":digest([asdict(r) for r in repeats]),"grid":list(grid),"threshold":x,"calibration_metrics":m,
        "objective":"MEAN_CONSERVATIVE_BAD_DETECTION_AND_HEALTHY_ACCEPTANCE","human_calibration_verified":False}

def evaluate_holdout(private,adjudicated,freeze,repeats,*,expected_freeze_sha256,expected_labels_sha256):
    _bind(private,adjudicated,expected_labels_sha256)
    require(digest(freeze)==expected_freeze_sha256 and freeze["private_sha256"]==digest(private) and freeze["labels_sha256"]==expected_labels_sha256,"threshold freeze drift")
    by=_repeats(private,adjudicated,repeats,"HOLDOUT")
    return _evaluate(private,adjudicated,by,score(freeze["threshold"]))|{"freeze_sha256":expected_freeze_sha256,
        "holdout_repeats_sha256":digest([asdict(r) for r in repeats]),"human_calibration_verified":False,
        "limitations":"Trusted custodian must authenticate reviewers, verify evidence bytes, preserve temporal custody and establish actual independent stochastic runs."}
