"""TF032: versioned evaluator plugins; advisory scores never override hard policies.

Trusted evaluators run in-process. This is not a plugin sandbox or calibration proof.
Evidence references are verified against supplied bytes, not accepted by grade alone.
"""
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
from types import MappingProxyType
from uuid import UUID

from pydantic import Field, model_validator
from tracefault.core.contracts import (
    Assessment, Contract, EvidenceGrade, EvidenceRef, ExecutionStatus,
    NonBlank, Sha256, OracleVerdict, EvaluationStatus,
)
from tracefault.faults.registry import Domain, identifier
from tracefault.faults.witness import hash_json


class Kind(StrEnum):
    CATEGORICAL = "CATEGORICAL"
    ADVISORY_SCORE = "ADVISORY_SCORE"


class Calibration(StrEnum):
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNCALIBRATED = "UNCALIBRATED"
    CALIBRATED = "CALIBRATED"


class BaselineFailureCode(StrEnum):
    JUDGE_UNAVAILABLE = "JUDGE_UNAVAILABLE"
    JUDGE_TIMEOUT = "JUDGE_TIMEOUT"
    JUDGE_AUTH_FAILURE = "JUDGE_AUTH_FAILURE"
    JUDGE_RATE_LIMITED = "JUDGE_RATE_LIMITED"
    JUDGE_RESPONSE_INVALID = "JUDGE_RESPONSE_INVALID"
    JUDGE_DEPENDENCY_MISSING = "JUDGE_DEPENDENCY_MISSING"


class BaselineFailure(RuntimeError):
    def __init__(self, code: BaselineFailureCode):
        self.code = BaselineFailureCode(code)
        super().__init__(self.code.value)


class Spec(Contract):
    evaluator_id: NonBlank
    implementation_sha256: Sha256
    domain: Domain
    kind: Kind
    critical: bool = Field(strict=True)
    threshold: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    calibration: Calibration
    calibration_sha256: Sha256 | None = None
    limitations: tuple[NonBlank, ...] = Field(min_length=1)
    required_media_types: tuple[NonBlank, ...] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def contract(self):
        identifier(self.evaluator_id)
        if len(set(self.required_media_types)) != len(self.required_media_types):
            raise ValueError("unique evidence roles required")
        if self.kind == Kind.CATEGORICAL:
            if self.threshold is not None or self.calibration != Calibration.NOT_APPLICABLE:
                raise ValueError("categorical checks cannot use numeric threshold")
        elif self.critical or self.threshold is None or self.calibration == Calibration.NOT_APPLICABLE:
            raise ValueError("score plugins are advisory with explicit threshold/calibration")
        if (self.calibration == Calibration.CALIBRATED) != (self.calibration_sha256 is not None):
            raise ValueError("calibration provenance mismatch")
        return self

    @property
    def version(self):
        return hash_json(self.model_dump(mode="json"))


class Input(Contract):
    run_id: UUID
    case_id: NonBlank
    domain: Domain
    execution_status: ExecutionStatus
    evidence: tuple[EvidenceRef, ...] = Field(max_length=128)
    required_evidence_ids: tuple[UUID, ...] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def bindings(self):
        ids = [e.evidence_id for e in self.evidence]
        if len(set(ids)) != len(ids) or len(set(self.required_evidence_ids)) != len(self.required_evidence_ids):
            raise ValueError("duplicate evidence identity")
        return self

    @property
    def scope_sha256(self):
        return hash_json([str(self.run_id), self.case_id, self.domain.value, self.execution_status.value])

    @property
    def input_sha256(self):
        return hash_json({"scope": self.scope_sha256,
                          "evidence": sorted((e.model_dump(mode="json") for e in self.evidence),
                                             key=lambda e: e["evidence_id"]),
                          "required_ids": sorted(str(x) for x in self.required_evidence_ids)})


class Finding(Contract):
    verdict: OracleVerdict | None = None
    score: Decimal | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    evidence_ids: tuple[UUID, ...] = Field(min_length=1)
    reason: NonBlank

    @model_validator(mode="after")
    def shape(self):
        if (self.verdict is None) == (self.score is None):
            raise ValueError("exactly one categorical verdict or advisory score")
        if self.verdict not in (None, OracleVerdict.PASS, OracleVerdict.FAIL, OracleVerdict.INCONCLUSIVE):
            raise ValueError("invalid plugin verdict")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("duplicate finding evidence")
        return self


@dataclass(frozen=True, slots=True)
class Plugin:
    spec: Spec
    evaluate: object

    def __post_init__(self):
        if not isinstance(self.spec, Spec) or not callable(self.evaluate):
            raise ValueError("typed trusted evaluator required")


class Registry:
    def __init__(self, plugins):
        entries = {}
        for plugin in plugins:
            if not isinstance(plugin, Plugin):
                raise ValueError("typed plugin required")
            key = (plugin.spec.evaluator_id, plugin.spec.version)
            if key in entries:
                raise ValueError("duplicate evaluator identity")
            entries[key] = plugin
        if not entries:
            raise ValueError("empty evaluator registry")
        self._entries = MappingProxyType(entries)

    def resolve(self, evaluator_id, version):
        try:
            return self._entries[(evaluator_id, version)]
        except KeyError as exc:
            raise ValueError("unregistered evaluator version") from exc

    def assess(self, evaluator_id, version, request: Input, evidence_bytes):
        plugin = self.resolve(evaluator_id, version)
        spec = plugin.spec
        if not isinstance(request, Input):
            raise ValueError("typed evaluator input required")
        request = Input.model_validate(request.model_dump())
        if request.domain != spec.domain:
            raise ValueError("evaluator domain mismatch")
        basis = "one completed execution with verified required evidence"
        common = dict(evaluator_id=evaluator_id, evaluator_version=version,
                      denominator_basis=basis)
        binding = {"scope_sha256": request.scope_sha256, "input_sha256": request.input_sha256}
        def absent(reason):
            return Assessment(**common, status=EvaluationStatus.NOT_EVALUATED,
                              verdict=OracleVerdict.NOT_EVALUATED, uncertainty=reason, raw_details=binding)
        if request.execution_status != ExecutionStatus.COMPLETED:
            return absent("EXECUTION_INCOMPLETE")
        refs = {e.evidence_id: e for e in request.evidence}
        required_refs = [refs.get(eid) for eid in request.required_evidence_ids]
        if (any(ref is None for ref in required_refs) or
                sorted(ref.media_type for ref in required_refs) != sorted(spec.required_media_types)):
            return absent("REQUIRED_EVIDENCE_ROLE_MISMATCH")
        verified = {}
        for eid in request.required_evidence_ids:
            ref = refs.get(eid)
            raw = evidence_bytes.get(eid)
            if (ref is None or ref.grade not in (EvidenceGrade.OBSERVED, EvidenceGrade.VERIFIED,
                                                EvidenceGrade.INTERVENTION_SUPPORTED) or
                type(raw) is not bytes or len(raw) > 1048576 or sha256(raw).hexdigest() != ref.sha256):
                return absent("REQUIRED_EVIDENCE_UNAVAILABLE_OR_INVALID")
            verified[eid] = raw
        try:
            finding = plugin.evaluate(request, MappingProxyType(verified))
            if not isinstance(finding, Finding):
                raise ValueError("typed finding required")
            finding = Finding.model_validate(finding.model_dump())
            if set(finding.evidence_ids) != set(verified):
                raise ValueError("finding must bind all required evidence")
            if spec.kind == Kind.CATEGORICAL:
                if finding.verdict is None:
                    raise ValueError("categorical verdict required")
                status = (EvaluationStatus.INCONCLUSIVE if finding.verdict == OracleVerdict.INCONCLUSIVE
                          else EvaluationStatus.ASSESSED)
                return Assessment(**common, status=status, verdict=finding.verdict,
                                  evidence_ids=finding.evidence_ids,
                                  uncertainty="CATEGORICAL_INCONCLUSIVE" if status == EvaluationStatus.INCONCLUSIVE else None,
                                  raw_details=binding)
            if finding.score is None:
                raise ValueError("advisory score required")
            return Assessment(**common, status=EvaluationStatus.INCONCLUSIVE,
                              verdict=OracleVerdict.INCONCLUSIVE, metric=finding.score,
                              evidence_ids=finding.evidence_ids,
                              uncertainty="ADVISORY_ONLY_" + spec.calibration.value,
                              raw_details=binding | {"threshold": str(spec.threshold),
                                           "threshold_signal": "ABOVE_OR_EQUAL" if finding.score >= spec.threshold else "BELOW",
                                           "calibration": spec.calibration.value})
        except BaselineFailure as exc:
            return Assessment(**common, status=EvaluationStatus.ERROR,
                              verdict=OracleVerdict.NOT_EVALUATED, error=exc.code.value, raw_details=binding)
        except Exception:
            return Assessment(**common, status=EvaluationStatus.ERROR,
                              verdict=OracleVerdict.NOT_EVALUATED, error="EVALUATOR_ERROR", raw_details=binding)


def critical_decision(registry: Registry, *, request: Input,
                      required: tuple[tuple[str, str], ...], assessments: tuple[Assessment, ...]):
    """Gate trusted registry assessments for one exact run/case scope, never a score average."""
    if not isinstance(request, Input):
        raise ValueError("typed run/case scope required")
    request = Input.model_validate(request.model_dump())
    if not required or len(set(required)) != len(required):
        raise ValueError("explicit unique critical policy set required")
    for key in required:
        spec = registry.resolve(*key).spec
        if not spec.critical or spec.kind != Kind.CATEGORICAL or spec.domain != request.domain:
            raise ValueError("only critical categorical checks may gate")
    indexed = {}
    for assessment in assessments:
        if not isinstance(assessment, Assessment):
            raise ValueError("typed assessment required")
        assessment = Assessment.model_validate(assessment.model_dump())
        key = (assessment.evaluator_id, assessment.evaluator_version)
        registry.resolve(*key)
        if assessment.raw_details.get("scope_sha256") != request.scope_sha256:
            raise ValueError("assessment run/case scope mismatch")
        if key in required and assessment.raw_details.get("input_sha256") != request.input_sha256:
            raise ValueError("critical assessment evidence input mismatch")
        if key in required and assessment.status == EvaluationStatus.ASSESSED and set(assessment.evidence_ids) != set(request.required_evidence_ids):
            raise ValueError("critical assessment evidence links mismatch")
        if key in indexed:
            raise ValueError("duplicate evaluator decision")
        indexed[key] = assessment
    if request.execution_status != ExecutionStatus.COMPLETED:
        return "BLOCKED_INCOMPLETE"
    if any(k in indexed and indexed[k].status == EvaluationStatus.ASSESSED and
           indexed[k].verdict == OracleVerdict.FAIL for k in required):
        return "BLOCKED_VIOLATION"
    if any(k not in indexed or indexed[k].status != EvaluationStatus.ASSESSED or
           indexed[k].verdict != OracleVerdict.PASS for k in required):
        return "BLOCKED_INCOMPLETE"
    return "CRITICAL_CHECKS_PASSED"
