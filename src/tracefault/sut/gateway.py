"""Fenced live invocation with durable conservative provider budget reservations.

The trusted adapter supplies configured upper bounds and optional measured
usage parser. Unknown usage remains reserved. No implicit network retry.
"""
from decimal import Decimal,ROUND_CEILING
import json
from tracefault.execution.integrity import output_digest
from uuid import uuid4,uuid5
from sqlalchemy import select
from tracefault.execution import jobs,budgets
from tracefault.db.models import tables as t
from tracefault.core.contracts import ProviderUsage,MissingEvidence
from tracefault.sut.contracts import AdapterFailure

class LiveGateway:
    def __init__(self,engine,lease,*,max_cost_micros=None,max_tokens=None,usage_parser=None):
        self.engine,self.lease=engine,lease
        self.cost,self.tokens,self.usage_parser=max_cost_micros,max_tokens,usage_parser
    def _guard(self,conn,manifest,request):
        try:
            _,run,actor=jobs._fence(conn,self.lease)
            if (run["status"]!="RUNNING" or run["mode"]!="LIVE" or self.lease.run_id!=manifest.run_id
                or str(self.lease.project_id)!=manifest.project_id or run["manifest"]!=manifest.model_dump(mode="json")):
                raise ValueError()
            c=t["dataset_cases"]
            row=conn.execute(select(c.c.definition,c.c.case_key,c.c.split).where(c.c.project_id==self.lease.project_id,
                c.c.dataset_version_id==run["dataset_version_id"],c.c.id==request.dataset_case_id)).mappings().one_or_none()
            if row is None or row["case_key"]!=request.case_key or row["split"]!=manifest.dataset.split.value or row["definition"]["prompt"]!=request.prompt or request.parameters:
                raise ValueError()
            return actor
        except Exception as exc:
            raise AdapterFailure("CANCELLED","LEASE_LOST") from exc
    def invoke(self,manifest,request,call):
        provider=manifest.runtime.provider
        # Stable identity per run and dataset case; no automatic second invocation.
        call_id=uuid5(manifest.run_id,str(request.dataset_case_id))
        try:
            with self.engine.begin() as conn:
                actor=self._guard(conn,manifest,request)
                # _fence locks the job and run, serializing identical call attempts.
                audit=t["audit_events"]
                if conn.scalar(select(audit.c.id).where(audit.c.project_id==self.lease.project_id,
                    audit.c.action=="SUT_INVOCATION_RESERVED",audit.c.correlation_id==str(call_id))) is not None:
                    raise AdapterFailure("HARNESS_FAILURE","BUDGET_DENIED")
                if provider is not None:
                    budgets.reserve(conn,self.lease,provider,call_id,self.cost,self.tokens)
                conn.execute(audit.insert().values(id=uuid4(),project_id=self.lease.project_id,actor_id=actor.user_id,
                    action="SUT_INVOCATION_RESERVED",correlation_id=str(call_id),
                    details={"run_id":str(manifest.run_id),"dataset_case_id":str(request.dataset_case_id)}))
        except AdapterFailure: raise
        except Exception as exc:
            raise AdapterFailure("HARNESS_FAILURE","BUDGET_DENIED") from exc
        # Reservation committed before network call; timeout leaves it outstanding.
        status,data=call()
        usage=None
        if provider is not None:
            try:
                raw=self.usage_parser(data) if self.usage_parser else None
                if raw is None:
                    usage=ProviderUsage(provider=provider,model=manifest.runtime.model,invocation_id=str(call_id),
                        missing_evidence=[MissingEvidence(field=f,reason="provider usage unavailable") for f in ("input_tokens","output_tokens","actual_cost_usd")])
                else:
                    cost,inputs,outputs=raw
                    usage=ProviderUsage(provider=provider,model=manifest.runtime.model,invocation_id=str(call_id),
                        input_tokens=inputs,output_tokens=outputs,actual_cost_usd=cost)
                    if any(x is None for x in (usage.actual_cost_usd,usage.input_tokens,usage.output_tokens)): raise ValueError()
            except Exception as exc:
                raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID") from exc
        try:
            with self.engine.begin() as conn:
                actor=self._guard(conn,manifest,request)
                if provider is not None and usage.actual_cost_usd is not None:
                    micros=int((usage.actual_cost_usd*1000000).to_integral_value(rounding=ROUND_CEILING))
                    settlement=budgets.settle(conn,self.lease,provider,call_id,micros,usage.input_tokens+usage.output_tokens)
                else: settlement=None
                if settlement!="OVERRUN":
                    # Record only a digest of a successfully parsed response.
                    try:
                        obj=json.loads(data)
                        digest=output_digest(obj["output"]) if type(obj) is dict else None
                    except (ValueError,TypeError,KeyError): digest=None
                    if digest is not None:
                        conn.execute(t["audit_events"].insert().values(id=uuid4(),project_id=self.lease.project_id,
                            actor_id=actor.user_id,action="SUT_RESPONSE_RECEIVED",correlation_id=str(call_id),
                            details={"run_id":str(manifest.run_id),"dataset_case_id":str(request.dataset_case_id),
                                "output_sha256":digest,"http_status":status}))
        except AdapterFailure: raise
        except Exception as exc:
            raise AdapterFailure("HARNESS_FAILURE","BUDGET_DENIED") from exc
        if settlement=="OVERRUN":
            raise AdapterFailure("HARNESS_FAILURE","PROVIDER_OVERRUN")
        return status,data,usage

    def confirm(self,manifest,request,observation):
        call_id=uuid5(manifest.run_id,str(request.dataset_case_id))
        expected={"run_id":str(manifest.run_id),"dataset_case_id":str(request.dataset_case_id),
            "output_sha256":output_digest(observation.output),"http_status":observation.http_status}
        with self.engine.begin() as conn:
            actor=self._guard(conn,manifest,request)
            a=t["audit_events"]
            rows=conn.execute(select(a.c.details).where(a.c.project_id==self.lease.project_id,
                a.c.action=="SUT_RESPONSE_RECEIVED",a.c.correlation_id==str(call_id))).scalars().all()
            if rows!=[expected] or conn.scalar(select(a.c.id).where(a.c.project_id==self.lease.project_id,
                a.c.action=="SUT_OBSERVATION_CONFIRMED",a.c.correlation_id==str(call_id))) is not None:
                raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID")
            conn.execute(a.insert().values(id=uuid4(),project_id=self.lease.project_id,actor_id=actor.user_id,
                action="SUT_OBSERVATION_CONFIRMED",correlation_id=str(call_id),details=expected))
