"""SUT contracts contain no expected answer or evaluator verdict."""
from enum import StrEnum
from uuid import UUID
from pydantic import Field,JsonValue,model_validator
from tracefault.core.contracts import (
    Contract,NonBlank,Sha256,ExecutionStatus,ExperimentMode,ExecutionProvenance,
    PROVENANCE_BY_MODE,MissingEvidence,ProviderUsage,RunManifest
)

class Phase(StrEnum):
    PREPARE="PREPARE"
    INJECT="INJECT"
    INVOKE="INVOKE"
    OBSERVE="OBSERVE"
    RESTORE="RESTORE"
    CLEANUP="CLEANUP"

class Request(Contract):
    dataset_case_id:UUID
    case_key:NonBlank
    prompt:NonBlank
    parameters:dict[str,JsonValue]=Field(default_factory=dict)

class Observation(Contract):
    output:JsonValue
    http_status:int|None=Field(default=None,ge=100,le=599,strict=True)
    provider_usage:ProviderUsage|None=None
    source_evidence_id:UUID|None=None
    source_sha256:Sha256|None=None
    missing_evidence:tuple[MissingEvidence,...]=()

    @model_validator(mode="after")
    def lineage(self):
        if (self.source_evidence_id is None)!=(self.source_sha256 is None):
            raise ValueError("recorded evidence identity and digest required together")
        return self

class Failure(Contract):
    phase:Phase
    status:ExecutionStatus
    code:NonBlank

class Result(Contract):
    mode:ExperimentMode
    provenance:ExecutionProvenance
    status:ExecutionStatus
    request_processed:bool
    invocation_attempted:bool
    observation:Observation|None=None
    failures:tuple[Failure,...]=()
    missing_evidence:tuple[MissingEvidence,...]=()
    latency_ns:int=Field(ge=0,strict=True)

    @model_validator(mode="after")
    def honest(self):
        if PROVENANCE_BY_MODE[self.mode]!=self.provenance:
            raise ValueError("execution provenance mismatch")
        if self.status==ExecutionStatus.COMPLETED:
            if self.observation is None or self.failures or not self.request_processed:
                raise ValueError("completed execution requires observation and successful cleanup")
        elif not self.failures or not self.missing_evidence:
            raise ValueError("failed execution requires explicit reason")
        if self.observation and self.observation.provider_usage and self.mode!=ExperimentMode.LIVE:
            raise ValueError("non-live result cannot claim live provider usage")
        if self.status==ExecutionStatus.COMPLETED and self.mode==ExperimentMode.RECORDED_REPLAY:
            if self.observation.source_evidence_id is None:
                raise ValueError("replay requires source artifact lineage")
        return self

class AdapterFailure(RuntimeError):
    """A finite typed reason, not arbitrary exception content."""
    CODES={
        "MISSING_FIXTURE","REPLAY_UNAVAILABLE","REPLAY_INVALID","MODE_UNSUPPORTED",
        "IDENTITY_MISMATCH","LEASE_LOST","BUDGET_DENIED","PROVIDER_OVERRUN",
        "TIMEOUT","CONNECTION_FAILED","AUTH_FAILED","RATE_LIMITED","HTTP_REJECTED",
        "RESPONSE_INVALID","RESPONSE_TOO_LARGE","UNEXPECTED_FAILURE","CANCELLED",
        "CLEANUP_FAILED","RESTORE_FAILED","REQUEST_INVALID",
    }
    def __init__(self,status,code):
        self.status=ExecutionStatus(status)
        if self.status==ExecutionStatus.COMPLETED or code not in self.CODES:
            raise ValueError("invalid adapter failure")
        self.code=code
        super().__init__(code)
