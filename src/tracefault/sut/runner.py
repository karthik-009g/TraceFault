"""Adapter lifecycle orchestration. No fallback and no behavioral assessment."""
from abc import ABC,abstractmethod
from time import monotonic_ns
from tracefault.core.contracts import RunManifest,ExperimentMode,ExecutionStatus,PROVENANCE_BY_MODE,MissingEvidence
from tracefault.sut.contracts import Request,Observation,Result,Phase,Failure,AdapterFailure

class Adapter(ABC):
    modes=frozenset()
    def __init__(self,key,version):
        if not isinstance(key,str) or not key.strip() or not isinstance(version,str) or not version.strip():
            raise ValueError("exact adapter identity required")
        self.key,self.version=key,version
    @abstractmethod
    def prepare(self,manifest,request): ...
    @abstractmethod
    def invoke(self,state,manifest,request): ...
    @abstractmethod
    def observe(self,state,response,manifest,request): ...
    @abstractmethod
    def cleanup(self,state,manifest,request): ...
    def confirm(self,manifest,request,observation):
        # LIVE adapters must implement durable observation confirmation.
        if manifest.execution_mode==ExperimentMode.LIVE:
            raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID")
    def inject(self,state,manifest,request):
        raise AdapterFailure("HARNESS_FAILURE","MODE_UNSUPPORTED")
    def restore(self,state,manifest,request):
        raise AdapterFailure("HARNESS_FAILURE","MODE_UNSUPPORTED")

def _failure(phase,exc):
    if isinstance(exc,AdapterFailure):
        return Failure(phase=phase,status=exc.status,code=exc.code)
    return Failure(phase=phase,status=ExecutionStatus.HARNESS_FAILURE,
        code="CLEANUP_FAILED" if phase==Phase.CLEANUP else "RESTORE_FAILED" if phase==Phase.RESTORE else "UNEXPECTED_FAILURE")

def execute(adapter,manifest,request,capture,*,cancelled=lambda:False):
    manifest=RunManifest.model_validate(manifest.model_dump(mode="json"))
    request=Request.model_validate(request.model_dump(mode="json"))
    mode=manifest.execution_mode
    started=monotonic_ns()
    failures=[];state=None;observation=None;attempted=False;prepared=False;injected=False
    def check():
        if cancelled(): raise AdapterFailure("CANCELLED","CANCELLED")
    def result():
        status=failures[0].status if failures else ExecutionStatus.COMPLETED
        # Unsuccessful cleanup/restore makes this result ineligible for assessment.
        if any(f.phase in {Phase.RESTORE,Phase.CLEANUP} for f in failures):
            status=ExecutionStatus.HARNESS_FAILURE
        return Result(mode=mode,provenance=PROVENANCE_BY_MODE[mode],status=status,
            request_processed=observation is not None,invocation_attempted=attempted,
            observation=observation,failures=tuple(failures),
            missing_evidence=tuple(MissingEvidence(field=f.phase.value,reason=f.code) for f in failures),
            latency_ns=monotonic_ns()-started)
    if (str(capture.project_id)!=manifest.project_id or capture.run_id!=manifest.run_id
            or capture.dataset_case_id!=request.dataset_case_id):
        raise ValueError("capture scope mismatch")
    phase=Phase.PREPARE
    with capture.span("CASE",{"mode":mode.value},payload_withheld=True):
        try:
            if (adapter.key,adapter.version)!=(manifest.sut.adapter,manifest.sut.version):
                raise AdapterFailure("HARNESS_FAILURE","IDENTITY_MISMATCH")
            if mode not in adapter.modes:
                raise AdapterFailure("HARNESS_FAILURE","MODE_UNSUPPORTED")
            with capture.span("PREPARE"):
                check()
                # prepare may fail after partially allocating; cleanup(None) must be safe.
                prepared=True
                state=adapter.prepare(manifest,request)
            if mode==ExperimentMode.FAULT_INJECTED:
                phase=Phase.INJECT
                with capture.span("PREPARE"):
                    check()
                    injected=True
                    adapter.inject(state,manifest,request)
            phase=Phase.INVOKE
            with capture.span("EXECUTE",payload_withheld=True):
                check()
                attempted=True
                response=adapter.invoke(state,manifest,request)
            phase=Phase.OBSERVE
            with capture.span("OBSERVE",payload_withheld=True):
                check()
                value=adapter.observe(state,response,manifest,request)
                observation=Observation.model_validate(value.model_dump(mode="json"))
                if observation.provider_usage and mode!=ExperimentMode.LIVE:
                    observation=None
                    raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID")
                if mode==ExperimentMode.RECORDED_REPLAY and observation.source_evidence_id is None:
                    observation=None
                    raise AdapterFailure("HARNESS_FAILURE","REPLAY_INVALID")
        except Exception as exc:
            failures.append(_failure(phase,exc))
        finally:
            if injected:
                try:
                    with capture.span("CLEANUP"): adapter.restore(state,manifest,request)
                except Exception as exc: failures.append(_failure(Phase.RESTORE,exc))
            if prepared:
                try:
                    with capture.span("CLEANUP"): adapter.cleanup(state,manifest,request)
                except Exception as exc: failures.append(_failure(Phase.CLEANUP,exc))
        if not failures and mode==ExperimentMode.LIVE:
            try:
                with capture.span("OBSERVE"): adapter.confirm(manifest,request,observation)
            except Exception as exc: failures.append(_failure(Phase.OBSERVE,exc))
    return result()
