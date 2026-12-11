"""TF033 advisory baselines, isolated from ground-truth and critical policies.

The legacy comparator is supplied by trusted application configuration and is
never imported by the core. Groq and DeepEval adapters consume explicit recorded
or controlled-contract evidence only. No implicit network, credential loading,
fallback, or live-provider claim. Live judge execution requires a separately
authorized provider-budgeted adapter and independent calibration.
"""
from decimal import Decimal
from hashlib import sha256
import json

from pydantic import Field, model_validator
from tracefault.core.contracts import Contract, NonBlank, Sha256
from tracefault.evaluators.registry import (
    BaselineFailure, BaselineFailureCode as Error, Calibration, Finding, Kind, Plugin, Spec,
)
from tracefault.faults.registry import Domain

CASE_MEDIA = "application/vnd.tracefault.eval-case+json"
JUDGE_MEDIA = "application/vnd.tracefault.judge-record+json"


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def parse_json(data):
    def bad_constant(_):
        raise ValueError("nonfinite JSON")
    return json.loads(data, object_pairs_hook=unique_object, parse_constant=bad_constant)


class Case(Contract):
    schema_version: NonBlank
    run_id: NonBlank
    case_id: NonBlank
    prompt: NonBlank = Field(max_length=16384)
    expected: NonBlank = Field(max_length=65536)
    actual: NonBlank = Field(max_length=65536)

    @model_validator(mode="after")
    def schema(self):
        if self.schema_version != "tf-eval-case-v1":
            raise ValueError("unknown evaluation case schema")
        return self


class JudgeRecord(Contract):
    schema_version: NonBlank
    backend: NonBlank
    backend_version: NonBlank
    model: NonBlank
    rubric_sha256: Sha256
    case_sha256: Sha256
    provenance: NonBlank
    status: NonBlank
    response: dict | None = None

    @model_validator(mode="after")
    def honest(self):
        if self.schema_version != "tf-judge-record-v1" or self.backend not in {"GROQ", "DEEPEVAL"}:
            raise ValueError("unknown judge schema or backend")
        if self.provenance not in {"CONTROLLED_CONTRACT", "RECORDED_ARTIFACT"}:
            raise ValueError("this bridge cannot assert live invocation")
        allowed = {"COMPLETED"} | {e.value for e in Error}
        if self.status not in allowed:
            raise ValueError("unknown judge status")
        if (self.status == "COMPLETED") != (self.response is not None):
            raise ValueError("judge failure cannot carry success response")
        return self


def _case(request, evidence):
    by_media = {e.media_type: (e.evidence_id, evidence[e.evidence_id])
                for e in request.evidence if e.evidence_id in evidence}
    eid, raw = by_media[CASE_MEDIA]
    case = Case.model_validate(parse_json(raw))
    if case.case_id != request.case_id or case.run_id != str(request.run_id):
        raise ValueError("evaluation case scope mismatch")
    return case, raw, by_media


def _score(value):
    if type(value) not in (int, float, Decimal):
        raise ValueError("numeric judge score required")
    value = Decimal(str(value))
    if not value.is_finite() or not 0 <= value <= 1:
        raise ValueError("score outside unit interval")
    return value


def legacy_plugin(compare, *, implementation_sha256, threshold=Decimal("0.85")):
    """Trusted, source-pinned historical comparison. Never a semantic oracle."""
    if not callable(compare):
        raise ValueError("legacy comparator must be explicitly configured")
    spec = Spec(evaluator_id="legacy.sql-comparator", implementation_sha256=implementation_sha256,
                domain=Domain.SQL, kind=Kind.ADVISORY_SCORE, critical=False, threshold=threshold,
                calibration=Calibration.UNCALIBRATED, required_media_types=(CASE_MEDIA,),
                limitations=("Token overlap can ignore reversed operators.",
                             "Historical structural similarity only; not SQL equivalence."))
    def evaluate(request, evidence):
        case, _, _ = _case(request, evidence)
        result = compare(case.expected, case.actual)
        return Finding(score=_score(result.structural_score), evidence_ids=request.required_evidence_ids,
                       reason="LEGACY_COMPARATOR_ONLY")
    return Plugin(spec, evaluate)


def _groq_score(response, model):
    if response.get("model") != model:
        raise ValueError("provider model mismatch")
    choices = response.get("choices")
    if type(choices) is not list or len(choices) != 1:
        raise ValueError("one completed choice required")
    choice = choices[0]
    if choice.get("finish_reason") != "stop" or choice.get("message", {}).get("role") != "assistant":
        raise ValueError("incomplete or invalid judge message")
    content = choice["message"].get("content")
    if type(content) is not str:
        raise ValueError("JSON judge content required")
    verdict = parse_json(content)
    if type(verdict) is not dict or set(verdict) != {"score"}:
        raise ValueError("strict score schema required")
    return _score(verdict["score"])


def _deepeval_score(response):
    # Explicit exported metric output contract; not a direct import of DeepEval.
    if set(response) != {"metric", "score", "error"} or response["metric"] != "SQL Semantic Fidelity" or response["error"] is not None:
        raise ValueError("incomplete DeepEval metric")
    return _score(response["score"])


def judge_plugin(*, backend, backend_version, model, rubric_sha256, implementation_sha256,
                 threshold=Decimal("0.75")):
    if backend not in {"GROQ", "DEEPEVAL"}:
        raise ValueError("explicit judge backend required")
    # Validate and bind configured identifiers without invoking the provider.
    for value in (backend_version, model):
        if type(value) is not str or not value.strip() or len(value) > 256:
            raise ValueError("exact version/model required")
    if type(rubric_sha256) is not str or len(rubric_sha256) != 64 or any(c not in "0123456789abcdef" for c in rubric_sha256):
        raise ValueError("rubric digest required")
    # Include immutable configuration in version identity.
    config = json.dumps([implementation_sha256, backend, backend_version, model, rubric_sha256],
                        separators=(",", ":")).encode()
    spec = Spec(evaluator_id="judge." + backend.lower(), implementation_sha256=sha256(config).hexdigest(),
                domain=Domain.SQL, kind=Kind.ADVISORY_SCORE, critical=False, threshold=threshold,
                calibration=Calibration.UNCALIBRATED, required_media_types=(CASE_MEDIA, JUDGE_MEDIA),
                limitations=("Recorded or controlled-contract evidence only; live execution unverified.",
                             "Human calibration, stochastic repeats and provider billing are not established."))
    def evaluate(request, evidence):
        try:
            case, raw, by_media = _case(request, evidence)
            record = JudgeRecord.model_validate(parse_json(by_media[JUDGE_MEDIA][1]))
            if (record.backend, record.backend_version, record.model, record.rubric_sha256, record.case_sha256) != (
                    backend, backend_version, model, rubric_sha256, sha256(raw).hexdigest()):
                raise ValueError("judge observation/configuration lineage mismatch")
            if record.status != "COMPLETED":
                raise BaselineFailure(Error(record.status))
            score = (_groq_score(record.response, model) if backend == "GROQ"
                     else _deepeval_score(record.response))
            return Finding(score=score, evidence_ids=request.required_evidence_ids,
                           reason="UNCALIBRATED_JUDGE_ADVISORY_ONLY")
        except BaselineFailure:
            raise
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as exc:
            raise BaselineFailure(Error.JUDGE_RESPONSE_INVALID) from exc
    return Plugin(spec, evaluate)
