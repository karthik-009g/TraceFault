"""Scoped diagnosis routes, registered only for the local workbench."""
from typing import Annotated,Literal
from hashlib import sha256
from uuid import UUID
from fastapi import Request,Header,Query,Response
from pydantic import StrictBool
from tracefault.core.contracts import Contract,Sha256
from tracefault.api import investigations as svc

Auth=Annotated[str|None,Header()]
Limit=Annotated[int,Query(ge=1,le=100)]
Offset=Annotated[int,Query(ge=0,le=10000)]
class Proposal(Contract):
    case_execution_id:UUID
class Review(Contract):
    plan_sha256:Sha256
    approved:StrictBool
class GateDecision(Contract):
    comparison_sha256:Sha256
    decision:Literal["BLOCKED","REJECTED"]

def register(app,engine,identity,settings):
    prefix="/api/v1/projects/{project_id}"
    def corr(request):return request.state.correlation_id
    @app.get(prefix+"/hypotheses")
    def hypotheses(project_id:UUID,authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.connect() as c:return svc.list_hypotheses(c,identity(c,authorization),project_id,limit,offset)
    @app.post(prefix+"/hypotheses",status_code=201)
    def propose(project_id:UUID,body:Proposal,request:Request,authorization:Auth=None):
        with engine.begin() as c:return svc.propose(c,identity(c,authorization),project_id,body.case_execution_id,settings.store,corr(request))
    @app.post(prefix+"/hypotheses/{hypothesis_id}/review")
    def review(project_id:UUID,hypothesis_id:UUID,body:Review,request:Request,authorization:Auth=None):
        with engine.begin() as c:return svc.review(c,identity(c,authorization),project_id,hypothesis_id,body.plan_sha256,body.approved,corr(request))
    @app.post(prefix+"/hypotheses/{hypothesis_id}/replays",status_code=202)
    def schedule(project_id:UUID,hypothesis_id:UUID,request:Request,authorization:Auth=None):
        with engine.begin() as c:result=svc.schedule(c,identity(c,authorization),project_id,hypothesis_id,settings.store,settings.lock_hash,corr(request))
        for row in result.values():
            if row["status"]=="QUEUED":settings.wakeups.publish(row["run_id"])
        return result
    @app.post(prefix+"/hypotheses/{hypothesis_id}/comparison")
    def compare(project_id:UUID,hypothesis_id:UUID,request:Request,authorization:Auth=None):
        with engine.begin() as c:return svc.compare(c,identity(c,authorization),project_id,hypothesis_id,settings.store,corr(request))
    @app.get(prefix+"/release-gates")
    def gates(project_id:UUID,authorization:Auth=None,limit:Limit=50,offset:Offset=0):
        with engine.connect() as c:return svc.gates(c,identity(c,authorization),project_id,limit,offset)

    @app.post(prefix+"/release-gates/{gate_id}/decision")
    def gate_decision(project_id:UUID,gate_id:UUID,body:GateDecision,request:Request,authorization:Auth=None):
        with engine.begin() as c:return svc.decide_gate(c,identity(c,authorization),project_id,gate_id,body.comparison_sha256,body.decision,corr(request))
    @app.get(prefix+"/release-gates/{gate_id}/export")
    def gate_export(project_id:UUID,gate_id:UUID,request:Request,authorization:Auth=None):
        with engine.begin() as c:data=svc.export_gate(c,identity(c,authorization),project_id,gate_id,corr(request))
        return Response(data,media_type="application/json",headers={"Content-Disposition":"attachment; filename="+str(gate_id)+".json","X-Content-SHA256":sha256(data).hexdigest()})
