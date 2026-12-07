"""Application-independent evidence contracts. Validation is not runtime proof."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel, ConfigDict, Field, JsonValue, StrictInt, StringConstraints,
    field_validator, model_validator,
)

NonBlank = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]
Sha256 = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
ImageDigest = Annotated[str, StringConstraints(strict=True, pattern=r"^sha256:[0-9a-f]{64}$")]
NonnegativeInt = Annotated[StrictInt, Field(ge=0)]
NonnegativeDecimal = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]


class ExecutionStatus(StrEnum):
    COMPLETED = "COMPLETED"
    SUT_UNAVAILABLE = "SUT_UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    RATE_LIMITED = "RATE_LIMITED"
    AUTH_FAILURE = "AUTH_FAILURE"
    SANDBOX_FAILURE = "SANDBOX_FAILURE"
    HARNESS_FAILURE = "HARNESS_FAILURE"
    CANCELLED = "CANCELLED"
    SKIPPED = "SKIPPED"


class OracleVerdict(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"
    NOT_EVALUATED = "NOT_EVALUATED"


class EvaluationStatus(StrEnum):
    ASSESSED = "ASSESSED"
    ERROR = "ERROR"
    INCONCLUSIVE = "INCONCLUSIVE"
    NOT_EVALUATED = "NOT_EVALUATED"


class ExperimentMode(StrEnum):
    LIVE = "LIVE"
    FIXTURE = "FIXTURE"
    RECORDED_REPLAY = "RECORDED_REPLAY"
    FAULT_INJECTED = "FAULT_INJECTED"
    COUNTERFACTUAL_REPLAY = "COUNTERFACTUAL_REPLAY"


class ExperimentPurpose(StrEnum):
    SUT_CAPABILITY = "SUT_CAPABILITY"
    EVALUATOR_SENSITIVITY = "EVALUATOR_SENSITIVITY"
    FAULT_LOCALIZATION = "FAULT_LOCALIZATION"
    RELEASE_REGRESSION = "RELEASE_REGRESSION"
    JUDGE_CALIBRATION = "JUDGE_CALIBRATION"


class EvidenceGrade(StrEnum):
    OBSERVED = "OBSERVED"
    VERIFIED = "VERIFIED"
    HYPOTHESIS = "HYPOTHESIS"
    INTERVENTION_SUPPORTED = "INTERVENTION_SUPPORTED"
    UNVERIFIED = "UNVERIFIED"


class DatasetSplit(StrEnum):
    DEVELOPMENT = "DEVELOPMENT"
    VALIDATION = "VALIDATION"
    CALIBRATION = "CALIBRATION"
    HOLDOUT = "HOLDOUT"
    ADVERSARIAL = "ADVERSARIAL"


class MutationValidity(StrEnum):
    VALID_NON_EQUIVALENT = "VALID_NON_EQUIVALENT"
    VALID_POLICY_VIOLATION = "VALID_POLICY_VIOLATION"
    EQUIVALENT = "EQUIVALENT"
    UNREACHABLE_INVALID = "UNREACHABLE/INVALID"
    INCONCLUSIVE = "INCONCLUSIVE"


class ExecutionProvenance(StrEnum):
    ACTUAL_INVOCATION = "ACTUAL_INVOCATION"
    SYNTHETIC_FIXTURE = "SYNTHETIC_FIXTURE"
    RECORDED_ARTIFACT = "RECORDED_ARTIFACT"
    CONTROLLED_MUTATION = "CONTROLLED_MUTATION"
    CONTROLLED_SUBSTITUTION = "CONTROLLED_SUBSTITUTION"


PROVENANCE_BY_MODE = {
    ExperimentMode.LIVE: ExecutionProvenance.ACTUAL_INVOCATION,
    ExperimentMode.FIXTURE: ExecutionProvenance.SYNTHETIC_FIXTURE,
    ExperimentMode.RECORDED_REPLAY: ExecutionProvenance.RECORDED_ARTIFACT,
    ExperimentMode.FAULT_INJECTED: ExecutionProvenance.CONTROLLED_MUTATION,
    ExperimentMode.COUNTERFACTUAL_REPLAY: ExecutionProvenance.CONTROLLED_SUBSTITUTION,
}


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("timestamp must be timezone-aware UTC")
    return value


class Contract(BaseModel):
    # Frozen prevents attribute reassignment; nested JSON is not durable immutable
    # storage. TF015 supplies content-addressed artifact persistence.
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class MissingEvidence(Contract):
    field: NonBlank
    reason: NonBlank


class SUTVersion(Contract):
    adapter: NonBlank
    version: NonBlank


class DatasetVersion(Contract):
    id: NonBlank
    sha256: Sha256
    split: DatasetSplit


class EnvironmentSnapshot(Contract):
    clock_utc: datetime
    role: NonBlank
    db_image_digest: ImageDigest | None = None
    migration_hash: Sha256 | None = None
    seed_hash: Sha256 | None = None
    sql_engine_version: NonBlank | None = None
    retrieval_corpus_hash: Sha256 | None = None
    tool_policy_hash: Sha256 | None = None
    snapshot_hash: Sha256 | None = None

    _utc_clock = field_validator("clock_utc")(utc)


class RuntimeSpec(Contract):
    python_lock_hash: Sha256
    container_digests: tuple[ImageDigest, ...]
    seed: StrictInt
    budget_usd: NonnegativeDecimal
    provider: NonBlank | None = None
    model: NonBlank | None = None
    prompt_hash: Sha256 | None = None

    @model_validator(mode="after")
    def model_identity(self):
        if self.provider is not None and (self.model is None or self.prompt_hash is None):
            raise ValueError("provider requires exact model and prompt identity")
        return self


class MutationReference(Contract):
    id: NonBlank
    target: NonBlank
    operator: NonBlank
    witness_sha256: Sha256 | None = None
    validity: MutationValidity

    @model_validator(mode="after")
    def witnessed(self):
        if self.validity in {
            MutationValidity.VALID_NON_EQUIVALENT,
            MutationValidity.VALID_POLICY_VIOLATION,
        } and self.witness_sha256 is None:
            raise ValueError("valid mutation requires witness hash")
        return self


class IntegrityRecord(Contract):
    artifact_index_sha256: Sha256
    created_at_utc: datetime

    _utc_created = field_validator("created_at_utc")(utc)


class RunManifest(Contract):
    schema_version: Literal["3.0"] = "3.0"
    run_id: UUID
    purpose: ExperimentPurpose
    execution_mode: ExperimentMode
    project_id: NonBlank
    sut: SUTVersion
    evaluator_versions: dict[NonBlank, Sha256] = Field(min_length=1)
    dataset: DatasetVersion
    environment: EnvironmentSnapshot
    runtime: RuntimeSpec
    integrity: IntegrityRecord
    mutation: MutationReference | None = None
    source_run_id: UUID | None = None
    intervention_id: NonBlank | None = None
    missing_evidence: tuple[MissingEvidence, ...] = ()

    @model_validator(mode="after")
    def mode_lineage(self):
        mode = self.execution_mode
        if (mode == ExperimentMode.FAULT_INJECTED) != (self.mutation is not None):
            raise ValueError("fault mode and mutation identity must agree")
        if mode in {ExperimentMode.RECORDED_REPLAY, ExperimentMode.COUNTERFACTUAL_REPLAY}:
            if self.source_run_id is None or self.source_run_id == self.run_id:
                raise ValueError("replay requires a distinct source run")
        elif self.source_run_id is not None:
            raise ValueError("source_run_id only applies to replay modes")
        if (mode == ExperimentMode.COUNTERFACTUAL_REPLAY) != (self.intervention_id is not None):
            raise ValueError("counterfactual replay requires intervention identity")
        return self


class EvidenceRef(Contract):
    evidence_id: UUID
    sha256: Sha256
    grade: EvidenceGrade
    media_type: NonBlank


class ProviderUsage(Contract):
    provider: NonBlank
    model: NonBlank
    invocation_id: NonBlank
    input_tokens: NonnegativeInt | None = None
    output_tokens: NonnegativeInt | None = None
    actual_cost_usd: NonnegativeDecimal | None = None
    missing_evidence: tuple[MissingEvidence, ...] = ()

    @model_validator(mode="after")
    def unknown_usage(self):
        missing = {item.field for item in self.missing_evidence}
        for field in ("input_tokens", "output_tokens", "actual_cost_usd"):
            if getattr(self, field) is None and field not in missing:
                raise ValueError("unknown provider usage requires a reason: " + field)
        return self


def check_assessment(status: EvaluationStatus, verdict: OracleVerdict) -> None:
    allowed = {
        EvaluationStatus.ASSESSED: {OracleVerdict.PASS, OracleVerdict.FAIL},
        EvaluationStatus.ERROR: {OracleVerdict.NOT_EVALUATED, OracleVerdict.INCONCLUSIVE},
        EvaluationStatus.INCONCLUSIVE: {OracleVerdict.INCONCLUSIVE},
        EvaluationStatus.NOT_EVALUATED: {OracleVerdict.NOT_EVALUATED},
    }
    if verdict not in allowed[status]:
        raise ValueError("assessment status and verdict disagree")


class Assessment(Contract):
    evaluator_id: NonBlank
    evaluator_version: Sha256
    status: EvaluationStatus
    verdict: OracleVerdict
    evidence_ids: tuple[UUID, ...] = ()
    metric: NonnegativeDecimal | None = None
    denominator_basis: NonBlank
    uncertainty: NonBlank | None = None
    error: NonBlank | None = None
    raw_details: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def honest_assessment(self):
        check_assessment(self.status, self.verdict)
        if self.status == EvaluationStatus.ASSESSED and not self.evidence_ids:
            raise ValueError("assessed verdict requires evidence references")
        if self.status == EvaluationStatus.ERROR and self.error is None:
            raise ValueError("assessment error requires a reason")
        return self


class CaseRecord(Contract):
    run_id: UUID
    case_id: NonBlank
    execution_mode: ExperimentMode
    execution_provenance: ExecutionProvenance
    execution_status: ExecutionStatus
    evaluation_status: EvaluationStatus
    oracle_verdict: OracleVerdict
    request_processed: bool = Field(strict=True)
    auth_setup_validated: bool | None = Field(default=None, strict=True)
    http_status: Annotated[StrictInt, Field(ge=100, le=599)] | None = None
    original_prompt: NonBlank
    expected_semantics: dict[str, JsonValue]
    accepted_outputs: tuple[JsonValue, ...]
    refusal_conditions: tuple[NonBlank, ...]
    slice_tags: tuple[NonBlank, ...]
    split: DatasetSplit
    response_trace: tuple[UUID, ...] = ()
    raw_output: JsonValue = None
    generated_sql: NonBlank | None = None
    executed_sql: NonBlank | None = None
    state_before_sha256: Sha256 | None = None
    state_after_sha256: Sha256 | None = None
    oracle_observations: tuple[Assessment, ...] = ()
    judge_outputs: tuple[Assessment, ...] = ()
    evidence: tuple[EvidenceRef, ...] = ()
    semantic_evidence_ids: tuple[UUID, ...] = ()
    mutation: MutationReference | None = None
    source_run_id: UUID | None = None
    retry_count: NonnegativeInt
    latency_ms: NonnegativeDecimal | None = None
    provider_usage: ProviderUsage | None = None
    missing_evidence: tuple[MissingEvidence, ...] = ()

    @model_validator(mode="after")
    def enforce_truth(self):
        check_assessment(self.evaluation_status, self.oracle_verdict)
        if PROVENANCE_BY_MODE[self.execution_mode] != self.execution_provenance:
            raise ValueError("mode and provenance disagree; never relabel fixture as live")
        if self.execution_status != ExecutionStatus.COMPLETED:
            if self.evaluation_status == EvaluationStatus.ASSESSED:
                raise ValueError("incomplete execution cannot receive behavioral verdict")
            if not self.missing_evidence:
                raise ValueError("incomplete execution requires evidence-gap reason")
            if any(a.status == EvaluationStatus.ASSESSED for a in self.oracle_observations + self.judge_outputs):
                raise ValueError("failed execution cannot have assessed behavioral observations")
        elif not self.request_processed:
            raise ValueError("completed execution requires processed request")
        if self.http_status in (401, 403) and self.auth_setup_validated is not True:
            if self.execution_status == ExecutionStatus.COMPLETED:
                raise ValueError("unverified authentication denial is not completed behavior")
        if self.provider_usage is not None and self.execution_mode in {
            ExperimentMode.FIXTURE, ExperimentMode.RECORDED_REPLAY,
        }:
            raise ValueError("fixture/replay cannot claim current provider invocation")
        if (self.execution_mode == ExperimentMode.FAULT_INJECTED) != (self.mutation is not None):
            raise ValueError("fault mode requires matching mutation identity")
        if self.execution_mode in {ExperimentMode.RECORDED_REPLAY, ExperimentMode.COUNTERFACTUAL_REPLAY}:
            if self.source_run_id is None or self.source_run_id == self.run_id:
                raise ValueError("replay requires distinct source run")
        elif self.source_run_id is not None:
            raise ValueError("unexpected replay source")
        links = {e.evidence_id: e for e in self.evidence}
        if len(links) != len(self.evidence):
            raise ValueError("duplicate evidence IDs")
        referenced = set(self.semantic_evidence_ids)
        for assessment in self.oracle_observations + self.judge_outputs:
            referenced.update(assessment.evidence_ids)
            if assessment.status == EvaluationStatus.ASSESSED:
                for eid in assessment.evidence_ids:
                    if eid not in links or links[eid].grade not in {
                        EvidenceGrade.OBSERVED, EvidenceGrade.VERIFIED,
                        EvidenceGrade.INTERVENTION_SUPPORTED,
                    }:
                        raise ValueError("hypothesis/unverified evidence cannot support assessed verdict")
        if not referenced <= links.keys():
            raise ValueError("dangling evidence reference")
        if self.evaluation_status == EvaluationStatus.ASSESSED:
            assessed = [a for a in self.oracle_observations if a.status == EvaluationStatus.ASSESSED]
            if not assessed:
                raise ValueError("behavioral assessment requires independent oracle observation")
            if self.oracle_verdict == OracleVerdict.PASS and (
                any(a.verdict != OracleVerdict.PASS for a in self.oracle_observations)
            ):
                raise ValueError("cannot PASS with failing or unassessed oracle")
            if self.oracle_verdict == OracleVerdict.FAIL and not any(
                a.verdict == OracleVerdict.FAIL for a in assessed
            ):
                raise ValueError("FAIL requires observed oracle violation")
        return self

    def validate_against_manifest(self, manifest: RunManifest) -> None:
        if (
            self.run_id != manifest.run_id
            or self.execution_mode != manifest.execution_mode
            or self.split != manifest.dataset.split
            or self.source_run_id != manifest.source_run_id
            or self.mutation != manifest.mutation
        ):
            raise ValueError("case and run manifest lineage differ")
        for assessment in self.oracle_observations + self.judge_outputs:
            if manifest.evaluator_versions.get(assessment.evaluator_id) != assessment.evaluator_version:
                raise ValueError("assessment evaluator version not declared in manifest")
        if self.provider_usage is not None and (
            self.provider_usage.provider != manifest.runtime.provider
            or self.provider_usage.model != manifest.runtime.model
        ):
            raise ValueError("provider/model mismatch with manifest")
