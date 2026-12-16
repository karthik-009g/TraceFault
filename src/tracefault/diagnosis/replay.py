"""TF058–061 bounded, evidence-linked controlled replay.

Handlers and allowed stage artifacts are trusted server registrations, never
user-provided executable code. Reviewer identity is supplied by trusted host;
this module does not authenticate users. Evidence supports a scoped intervention,
not universal causal attribution. No deployment or production writes.
"""
from dataclasses import dataclass,asdict
from enum import StrEnum
from hashlib import sha256
from time import monotonic_ns
from types import MappingProxyType
import json,re

def canonical(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
def digest(v):return sha256(canonical(v).encode()).hexdigest()
def check_hash(v):
    if type(v) is not str or not re.fullmatch(r"[0-9a-f]{64}",v):raise ValueError("pinned SHA-256 required")
def ident(v):
    if type(v) is not str or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}",v):raise ValueError("bounded identity required")

def validate_trace(records):
    """Validate bounded, single-root trace ancestry and times, fail closed."""
    if type(records) is not list or not 1<=len(records)<=128:
        raise ValueError("bounded trace required")
    fields={"trace_id","span_id","parent_id","stage","start_ns","end_ns","status","attributes","missing_evidence","evidence_ids"}
    by={};roots=[]
    for s in records:
        if type(s) is not dict or set(s)!=fields:
            raise ValueError("trace schema")
        for k,n in (("trace_id",32),("span_id",16)):
            if type(s[k]) is not str or not re.fullmatch(r"[0-9a-f]{"+str(n)+r"}",s[k]) or int(s[k],16)==0:
                raise ValueError("trace identity")
        if s["span_id"] in by or type(s["start_ns"]) is not int or type(s["end_ns"]) is not int or not 0<s["start_ns"]<=s["end_ns"]:
            raise ValueError("duplicate span or invalid time")
        if s["stage"] not in ("CASE","PREPARE","GENERATE","EXECUTE","RETRIEVE","TOOL","ORACLE","EVALUATE","PERSIST","ADAPTER") or s["status"] not in ("OK","ERROR"):
            raise ValueError("trace stage or status")
        if type(s["attributes"]) is not dict or type(s["missing_evidence"]) is not list or type(s["evidence_ids"]) is not list:
            raise ValueError("trace metadata")
        by[s["span_id"]]=s
        if s["parent_id"] is None:roots.append(s)
        elif type(s["parent_id"]) is not str:raise ValueError("parent identity")
    if len(roots)!=1 or roots[0]["stage"]!="CASE":raise ValueError("one CASE root required")
    root=roots[0]
    for s in records:
        if s["trace_id"]!=root["trace_id"]:raise ValueError("mixed traces")
        if s is root:continue
        if s["stage"]=="CASE":raise ValueError("nested CASE")
        seen={s["span_id"]};child=s
        while child is not root:
            parent=by.get(child["parent_id"])
            if parent is None or parent["span_id"] in seen or not parent["start_ns"]<=child["start_ns"]<=child["end_ns"]<=parent["end_ns"]:
                raise ValueError("orphan, cyclic or out-of-bounds span")
            seen.add(parent["span_id"]);child=parent
    return root

class Domain(StrEnum):
    SQL="SQL"
    RAG="RAG"
    AGENT="AGENT"
    DATA_ML="DATA_ML"

class Stage(StrEnum):
    SQL_GENERATION="SQL_GENERATION"
    SQL_EXECUTION="SQL_EXECUTION"
    RAG_RETRIEVAL="RAG_RETRIEVAL"
    RAG_GENERATION="RAG_GENERATION"
    AGENT_PLANNING="AGENT_PLANNING"
    AGENT_TOOL="AGENT_TOOL"
    ML_PREPROCESS="ML_PREPROCESS"
    ML_SCORE="ML_SCORE"
    ML_THRESHOLD="ML_THRESHOLD"

STAGES={
 Domain.SQL:{Stage.SQL_GENERATION,Stage.SQL_EXECUTION},
 Domain.RAG:{Stage.RAG_RETRIEVAL,Stage.RAG_GENERATION},
 Domain.AGENT:{Stage.AGENT_PLANNING,Stage.AGENT_TOOL},
 Domain.DATA_ML:{Stage.ML_PREPROCESS,Stage.ML_SCORE,Stage.ML_THRESHOLD},
}
ASSETS={
 Domain.SQL:{"sut","data","auth","environment","labels","database"},
 Domain.RAG:{"sut","data","auth","environment","labels","corpus"},
 Domain.AGENT:{"sut","data","auth","environment","labels","database"},
 Domain.DATA_ML:{"sut","data","auth","environment","labels","model"},
}

@dataclass(frozen=True,slots=True)
class Snapshot:
    domain:Domain
    case_id:str
    input_sha256:str
    seed:int
    clock:str
    assets:tuple[tuple[str,str],...]
    def __post_init__(self):
        if not isinstance(self.domain,Domain):raise ValueError("typed domain required")
        ident(self.case_id);check_hash(self.input_sha256)
        if type(self.seed) is not int or not -(2**63)<=self.seed<2**63:raise ValueError("bounded seed")
        if type(self.clock) is not str or not self.clock:raise ValueError("explicit frozen clock")
        if type(self.assets) is not tuple or tuple(sorted(self.assets))!=self.assets or len(dict(self.assets))!=len(self.assets) or set(dict(self.assets))!=ASSETS[self.domain]:
            raise ValueError("complete unique domain asset pins required")
        for _,v in self.assets:check_hash(v)
    @property
    def sha256(self):return digest(asdict(self))

@dataclass(frozen=True,slots=True)
class Artifact:
    stage:Stage
    content_json:str
    def __post_init__(self):
        if not isinstance(self.stage,Stage) or type(self.content_json) is not str or not 0<len(self.content_json.encode())<=65536:
            raise ValueError("bounded typed artifact required")
        if canonical(json.loads(self.content_json))!=self.content_json:raise ValueError("canonical artifact required")
    @classmethod
    def create(cls,stage,value):return cls(stage,canonical(value))
    @property
    def value(self):return json.loads(self.content_json)
    @property
    def sha256(self):return digest([self.stage.value,self.value])

@dataclass(frozen=True,slots=True)
class Run:
    snapshot_sha256:str
    artifact_sha256:str
    verdict:str
    output_sha256:str
    protected_before_sha256:str
    protected_restored_sha256:str
    evidence_json:str
    trace_json:str
    def __post_init__(self):
        for v in (self.snapshot_sha256,self.artifact_sha256,self.output_sha256,self.protected_before_sha256,self.protected_restored_sha256):check_hash(v)
        if self.verdict not in ("PASS","FAIL","NOT_EVALUATED"):raise ValueError("typed run verdict")
        for v in (self.evidence_json,self.trace_json):
            if type(v) is not str or not 0<len(v.encode())<=2*1024*1024 or canonical(json.loads(v))!=v:raise ValueError("canonical bounded evidence")
        if digest(json.loads(self.evidence_json)["output"])!=self.output_sha256:raise ValueError("output evidence mismatch")
        traces=json.loads(self.trace_json)
        root=validate_trace(traces)
        if self.verdict in ("PASS","FAIL") and any(s["status"]!="OK" for s in traces):raise ValueError("assessed execution contains failed span")
    @property
    def sha256(self):return digest(asdict(self))
    @property
    def signature(self):
        return (self.snapshot_sha256,self.artifact_sha256,self.verdict,self.output_sha256,
                self.protected_before_sha256,self.protected_restored_sha256)
    @property
    def restored(self):return self.protected_before_sha256==self.protected_restored_sha256

@dataclass(frozen=True,slots=True)
class Hypothesis:
    hypothesis_id:str
    test_id:str
    author_id:str
    domain:Domain
    stage:Stage
    snapshot_sha256:str
    baseline_run_sha256:str
    source_artifact_sha256:str
    replacement_artifact_sha256:str
    predicted_verdict:str
    rationale:str
    uncertainty:str
    def __post_init__(self):
        for v in (self.hypothesis_id,self.test_id,self.author_id):ident(v)
        if not isinstance(self.domain,Domain) or not isinstance(self.stage,Stage) or self.stage not in STAGES[self.domain]:raise ValueError("stage/domain mismatch")
        for v in (self.snapshot_sha256,self.baseline_run_sha256,self.source_artifact_sha256,self.replacement_artifact_sha256):check_hash(v)
        if self.source_artifact_sha256==self.replacement_artifact_sha256:raise ValueError("one non-noop substitution required")
        if self.predicted_verdict not in ("PASS","FAIL"):raise ValueError("discriminating prediction required")
        if any(type(v) is not str or not v.strip() or len(v)>512 for v in (self.rationale,self.uncertainty)):raise ValueError("explicit rationale and uncertainty")
    @property
    def sha256(self):return digest(asdict(self))

@dataclass(frozen=True,slots=True)
class Review:
    reviewer_id:str
    hypothesis_sha256:str
    approved:bool
    def __post_init__(self):
        ident(self.reviewer_id);check_hash(self.hypothesis_sha256)
        if type(self.approved) is not bool:raise ValueError("explicit review decision")

@dataclass(frozen=True,slots=True)
class Registration:
    test_id:str
    domain:Domain
    stage:Stage
    allowed_artifacts:tuple[str,...]
    snapshot:object
    execute:object
    def __post_init__(self):
        ident(self.test_id)
        if not isinstance(self.domain,Domain) or not isinstance(self.stage,Stage) or self.stage not in STAGES[self.domain] or not callable(self.snapshot) or not callable(self.execute):
            raise ValueError("trusted server registration required")
        if type(self.allowed_artifacts) is not tuple or not 2<=len(self.allowed_artifacts)<=16 or len(set(self.allowed_artifacts))!=len(self.allowed_artifacts):
            raise ValueError("explicit artifact allowlist")
        for v in self.allowed_artifacts:check_hash(v)

class Investigator:
    def __init__(self,registrations,*,max_replays=2,max_elapsed_ms=30000):
        regs=tuple(registrations)
        if not regs or any(not isinstance(r,Registration) for r in regs) or len({r.test_id for r in regs})!=len(regs):
            raise ValueError("unique registered tests required")
        if type(max_replays) is not int or not 1<=max_replays<=2 or type(max_elapsed_ms) is not int or not 1<=max_elapsed_ms<=60000:
            raise ValueError("bounded replay budget")
        self.registrations=MappingProxyType({r.test_id:r for r in regs})
        self.max_replays=max_replays;self.max_elapsed_ms=max_elapsed_ms

    def _registered(self,test_id,snapshot,artifact):
        r=self.registrations.get(test_id)
        if r is None or not isinstance(snapshot,Snapshot) or not isinstance(artifact,Artifact) or r.domain!=snapshot.domain or r.stage!=artifact.stage or artifact.sha256 not in r.allowed_artifacts:
            raise ValueError("unregistered test or artifact")
        if r.snapshot()!=snapshot:raise ValueError("frozen environment drift")
        return r

    def observe(self,test_id,snapshot,artifact):
        r=self._registered(test_id,snapshot,artifact)
        result=r.execute(snapshot,artifact)
        if not isinstance(result,Run) or result.snapshot_sha256!=snapshot.sha256 or result.artifact_sha256!=artifact.sha256:
            raise ValueError("execution lineage mismatch")
        protected_key={Domain.SQL:"database",Domain.AGENT:"database",Domain.RAG:"corpus",Domain.DATA_ML:"data"}[snapshot.domain]
        if result.protected_before_sha256!=dict(snapshot.assets)[protected_key]:raise ValueError("protected state does not match frozen asset")
        root=validate_trace(json.loads(result.trace_json))
        if root["attributes"].get("domain")!=snapshot.domain.value:raise ValueError("trace domain mismatch")
        if r.snapshot()!=snapshot:raise ValueError("post-execution environment drift")
        return result

    def investigate(self,hypothesis,review,snapshot,baseline,source,replacement):
        if not isinstance(hypothesis,Hypothesis) or not isinstance(review,Review) or not isinstance(baseline,Run):
            raise ValueError("typed investigation required")
        if (review.hypothesis_sha256!=hypothesis.sha256 or review.reviewer_id.casefold()==hypothesis.author_id.casefold() or
            (hypothesis.domain,hypothesis.stage)!=(snapshot.domain,source.stage) or source.stage!=replacement.stage or
            (hypothesis.snapshot_sha256,hypothesis.baseline_run_sha256,hypothesis.source_artifact_sha256,hypothesis.replacement_artifact_sha256)!=
            (snapshot.sha256,baseline.sha256,source.sha256,replacement.sha256) or
            (baseline.snapshot_sha256,baseline.artifact_sha256)!=(snapshot.sha256,source.sha256)):
            raise ValueError("review or evidence lineage mismatch")
        if not review.approved:return {"classification":"REVIEWER_REJECTED","replays":0,"release_eligible":False}
        self._registered(hypothesis.test_id,snapshot,source)
        self._registered(hypothesis.test_id,snapshot,replacement)
        if not baseline.restored or baseline.verdict!="FAIL":
            return {"classification":"INCONCLUSIVE","reason":"BASELINE_NOT_FAILED_AND_RESTORED","replays":0,"release_eligible":False}
        if self.max_replays<2:return {"classification":"INCONCLUSIVE","reason":"REPLAY_BUDGET","replays":0,"release_eligible":False}
        start=monotonic_ns()
        repeated=self.observe(hypothesis.test_id,snapshot,source)
        if repeated.signature!=baseline.signature:
            return {"classification":"INCONCLUSIVE","reason":"BASELINE_REPRODUCTION_DRIFT","replays":1,"release_eligible":False}
        if monotonic_ns()-start>=self.max_elapsed_ms*1_000_000:
            return {"classification":"INCONCLUSIVE","reason":"ELAPSED_BUDGET","replays":1,"release_eligible":False}
        after=self.observe(hypothesis.test_id,snapshot,replacement)
        stable=after.restored and after.protected_before_sha256==baseline.protected_before_sha256
        if not stable or after.verdict=="NOT_EVALUATED" or monotonic_ns()-start>=self.max_elapsed_ms*1_000_000:
            classification="INCONCLUSIVE"
        elif after.verdict=="PASS" and hypothesis.predicted_verdict=="PASS":
            classification="INTERVENTION_SUPPORTED"
        elif after.verdict=="FAIL" and hypothesis.predicted_verdict=="FAIL":
            classification="NEGATIVE_CONTROL_CONSISTENT"
        else:classification="PREDICTION_NOT_SUPPORTED"
        return {"classification":classification,"hypothesis":asdict(hypothesis),"review":asdict(review),
                "snapshot":asdict(snapshot),"source":asdict(source),"replacement":asdict(replacement),
                "baseline":asdict(baseline),"repeated":asdict(repeated),"intervened":asdict(after),
                "replays":2,"protected_restored":stable,"uncertainty":"SCOPED_DETERMINISTIC_INTERVENTION_ONLY",
                "release_eligible":False}
