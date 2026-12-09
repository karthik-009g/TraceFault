"""Bounded, isolated OpenTelemetry capture with explicit parent context."""
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID,uuid4
from opentelemetry import trace,context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status,StatusCode
from tracefault.traces.redaction import Stage,Gap,sanitize

@dataclass(frozen=True)
class SpanRecord:
    trace_id:str
    span_id:str
    parent_id:str|None
    stage:Stage
    start_ns:int
    end_ns:int
    status:str
    attributes:dict
    missing_evidence:tuple[Gap,...]
    evidence_ids:tuple[UUID,...]

class Capture:
    """One case per capture, sequential nested spans; never global instrumentation."""
    def __init__(self,project_id,run_id,dataset_case_id,correlation_id=None):
        if not all(isinstance(x,UUID) for x in (project_id,run_id,dataset_case_id)) or (correlation_id is not None and not isinstance(correlation_id,UUID)):
            raise ValueError("UUID trace scope required")
        self.project_id,self.run_id,self.dataset_case_id=project_id,run_id,dataset_case_id
        self.correlation_id=correlation_id or uuid4()
        self.exporter=InMemorySpanExporter()
        self.provider=TracerProvider(resource=Resource({"service.name":"tracefault"}),shutdown_on_exit=False)
        self.provider.add_span_processor(SimpleSpanProcessor(self.exporter))
        self.tracer=self.provider.get_tracer("tracefault.capture")
        self._stack=[]
        self._metadata={}
        self._started=0
        self._closed=False
    @contextmanager
    def span(self,stage,attributes=None,*,payload_withheld=False,missing=(),evidence_ids=()):
        if self._closed or self._started>=128: raise ValueError("capture closed or span limit reached")
        stage=Stage(stage)
        if (not self._stack and (self._started or stage!=Stage.CASE)) or (self._stack and stage==Stage.CASE):
            raise ValueError("one CASE root required")
        if type(payload_withheld) is not bool or len(missing)>16 or len(evidence_ids)>64 or any(not isinstance(e,UUID) for e in evidence_ids):
            raise ValueError("invalid trace evidence metadata")
        safe,gaps=sanitize(attributes)
        gaps=set(gaps)|{Gap(x) for x in missing}
        if payload_withheld: gaps.add(Gap.PAYLOAD_WITHHELD)
        parent=trace.set_span_in_context(self._stack[-1],context.Context()) if self._stack else context.Context()
        self._started+=1
        span=self.tracer.start_span(stage.value,context=parent,attributes=safe)
        sid=span.get_span_context().span_id
        self._stack.append(span)
        try:
            # No SDK span exposed; callers cannot inject attributes/events.
            yield
            span.set_status(Status(StatusCode.OK))
        except BaseException:
            gaps.add(Gap.STAGE_FAILED)
            span.set_status(Status(StatusCode.ERROR))
            raise
        finally:
            self._metadata[sid]=(tuple(sorted(gaps)),tuple(sorted(set(evidence_ids),key=str)))
            self._stack.pop()
            span.end()
    def records(self):
        if self._closed or self._stack or not self._started: raise ValueError("capture not complete")
        self.provider.force_flush()
        spans=self.exporter.get_finished_spans()
        if len(spans)!=self._started: raise ValueError("incomplete span capture")
        records=[]
        for s in sorted(spans,key=lambda s:s.start_time):
            gaps,links=self._metadata[s.context.span_id]
            records.append(SpanRecord(f"{s.context.trace_id:032x}",f"{s.context.span_id:016x}",
                f"{s.parent.span_id:016x}" if s.parent else None,Stage(s.name),
                s.start_time,s.end_time,s.status.status_code.name,dict(s.attributes),gaps,links))
        return tuple(records)
    def close(self):
        if self._stack: raise ValueError("active capture")
        self.provider.shutdown()
        self._closed=True
