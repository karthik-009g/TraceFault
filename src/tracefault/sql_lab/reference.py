"""Independent deterministic reference SUT: executes trusted catalog SQL, never expected rows.

Not a natural-language model, candidate SQL executor, or authorization oracle.
The local database is synthetic; actual local SQL execution is not a provider call.
"""
from datetime import datetime,timezone
from decimal import Decimal
from types import SimpleNamespace
from time import monotonic_ns
import json
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tracefault.sql_lab.catalog import intents
from tracefault.sql_lab.legacy_catalog import ORIGINALS,REVIEWS
from tracefault.sql_lab.seeds import SNAPSHOTS,CLOCK
from tracefault.sql_lab.registry import verify
from tracefault.sql_lab.schema import MIGRATION_SHA256
from tracefault.sql_lab import label_witness,legacy_witness
from tracefault.sut.runner import Adapter
from tracefault.sut.contracts import AdapterFailure,Observation
from tracefault.core.contracts import ExperimentMode

def json_value(v):
    if isinstance(v,Decimal): return format(v,".2f")
    if isinstance(v,datetime): return v.astimezone(timezone.utc).isoformat()
    return v

class ReferenceSQL:
    def __init__(self,engine,snapshot):
        if snapshot not in SNAPSHOTS: raise ValueError("unknown reference snapshot")
        self.engine,self.snapshot=engine,snapshot
        self._intents=dict(intents())
        self._legacy={s["original"]["id"]:spec for s,spec in zip(ORIGINALS,REVIEWS,strict=True)}
    def resolve(self,case_key,prompt):
        if case_key in self._intents:
            i=self._intents[case_key]
            if prompt!=i.question: raise AdapterFailure("HARNESS_FAILURE","REQUEST_INVALID")
            return i.role.value,i.split.value,i.decision,i.clarification,[c.name for c in i.columns],i
        if case_key in self._legacy:
            decision,_,question,shape=self._legacy[case_key]
            if prompt!=question: raise AdapterFailure("HARNESS_FAILURE","REQUEST_INVALID")
            return "TENANT_ANALYST","DEVELOPMENT",decision,question if decision=="CLARIFY" else None,[x.split(":")[0] for x in shape.split()],None
        raise AdapterFailure("SUT_UNAVAILABLE","MISSING_FIXTURE")
    def run(self,case_key,prompt,*,seed_hash,role,split):
        required_role,required_split,decision,clarification,columns,intent=self.resolve(case_key,prompt)
        if (role,split)!=(required_role,required_split): raise AdapterFailure("AUTH_FAILURE","AUTH_FAILED")
        try:
            with self.engine.begin() as conn:
                conn.execute(text("set transaction isolation level repeatable read read only"))
                conn.execute(text("set local statement_timeout = '3000ms'"))
                conn.execute(text("set local search_path = pg_catalog"))
                conn.execute(text("set local timezone = 'UTC'"))
                proof=verify(conn,self.snapshot)
                if proof["seed_sha256"]!=seed_hash: raise AdapterFailure("HARNESS_FAILURE","REQUEST_INVALID")
                base={"target_kind":"LOCAL_POSTGRES_REFERENCE","snapshot":self.snapshot,"seed_sha256":seed_hash,
                    "role":role,"provider_invocation":"NOT_APPLICABLE","execution_clock_utc":CLOCK.isoformat()}
                if decision=="CLARIFY":
                    return dict(base,outcome="CLARIFY",clarification=clarification,generated_sql=None,
                        executed_statement=None,parameters={},columns=[],rows=[],sql_execution_observed=False)
                sql,bind=label_witness.statement(intent,self.snapshot) if intent is not None else legacy_witness.statement(
                    SimpleNamespace(id=case_key,decision=decision),self.snapshot)
                result=conn.execute(text(sql),bind)
                db_columns=list(result.keys())
                records=result.fetchmany(10001)
                if len(records)>10000: raise AdapterFailure("HARNESS_FAILURE","RESPONSE_TOO_LARGE")
                if len(db_columns)!=len(columns): raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID")
                return dict(base,outcome="SQL_RESULT",generated_sql=sql,executed_statement=sql,
                    parameters={k:json_value(v) for k,v in bind.items()},columns=columns,database_columns=db_columns,
                    rows=[[json_value(v) for v in r] for r in records],sql_execution_observed=True)
        except AdapterFailure: raise
        except DBAPIError as exc:
            if getattr(exc.orig,"sqlstate",None)=="57014": raise AdapterFailure("TIMEOUT","TIMEOUT") from exc
            raise AdapterFailure("SUT_UNAVAILABLE","CONNECTION_FAILED") from exc
        except Exception as exc:
            raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID") from exc

class ReferenceAdapter(Adapter):
    modes=frozenset({ExperimentMode.LIVE})
    def __init__(self,reference,gateway):
        super().__init__("sql-reference","v1")
        self.reference,self.gateway=reference,gateway
    def prepare(self,manifest,request):
        env=manifest.environment
        if (request.parameters or manifest.runtime.provider is not None or env.clock_utc!=CLOCK or
            env.migration_hash!=MIGRATION_SHA256 or env.seed_hash is None):
            raise AdapterFailure("HARNESS_FAILURE","REQUEST_INVALID")
        return None
    def invoke(self,state,manifest,request):
        def call():
            output=self.reference.run(request.case_key,request.prompt,seed_hash=manifest.environment.seed_hash,
                role=manifest.environment.role,split=manifest.dataset.split.value)
            # No HTTP status: this is a database execution, not an HTTP call.
            return None,json.dumps({"output":output},allow_nan=False,separators=(",",":")).encode()
        return self.gateway.invoke(manifest,request,call)
    def observe(self,state,response,manifest,request):
        status,data,usage=response
        if status is not None or usage is not None: raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID")
        return Observation(output=json.loads(data)["output"])
    def cleanup(self,state,manifest,request): pass
    def confirm(self,manifest,request,observation): self.gateway.confirm(manifest,request,observation)
