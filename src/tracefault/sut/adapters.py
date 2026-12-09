"""Explicit fixture and recorded replay adapters, with no network fallback."""
import json
from copy import deepcopy
from tracefault.core.contracts import ExperimentMode
from tracefault.sut.contracts import Observation,AdapterFailure
from tracefault.sut.runner import Adapter

class FixtureAdapter(Adapter):
    modes=frozenset({ExperimentMode.FIXTURE})
    def __init__(self,key,version,fixtures):
        super().__init__(key,version)
        # Copy once; cannot read expected answers from the request.
        self._fixtures=deepcopy(fixtures)
    def prepare(self,manifest,request): return None
    def invoke(self,state,manifest,request):
        if request.case_key not in self._fixtures:
            raise AdapterFailure("SUT_UNAVAILABLE","MISSING_FIXTURE")
        return deepcopy(self._fixtures[request.case_key])
    def observe(self,state,response,manifest,request): return Observation(output=response)
    def cleanup(self,state,manifest,request): pass

class ReplayAdapter(Adapter):
    modes=frozenset({ExperimentMode.RECORDED_REPLAY})
    def __init__(self,key,version,source):
        super().__init__(key,version)
        self.source=source
    def prepare(self,manifest,request): return None
    def invoke(self,state,manifest,request):
        return self.source.load(manifest,request)
    def observe(self,state,response,manifest,request):
        data,evidence_id,digest=response
        try:
            # Explicit observation envelope, not a replayed verdict.
            value=json.loads(data)
            if type(value) is not dict or set(value)!={"output"}: raise ValueError()
            return Observation(output=value["output"],source_evidence_id=evidence_id,source_sha256=digest)
        except (ValueError,TypeError) as exc:
            raise AdapterFailure("HARNESS_FAILURE","REPLAY_INVALID") from exc
    def cleanup(self,state,manifest,request): pass
