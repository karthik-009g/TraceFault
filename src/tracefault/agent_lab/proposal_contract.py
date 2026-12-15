"""Bounded local HTTP proposal contract. No external provider or live inference.

The host, not remote proposal text, owns actor identity, confirmation and
database effects. A failed batch rolls back its own savepoint; the caller
owns the outer disposable transaction. No retries or arbitrary endpoint.
"""
from dataclasses import asdict
from urllib.parse import urlsplit
import json
import httpx
from tracefault.agent_lab.goals import Request
from tracefault.agent_lab.tools import Host,Status,valid_id,valid_key
from tracefault.agent_lab.reference import parse_proposal
from tracefault.agent_lab.sandbox import snapshot,digest

class ContractError(ValueError):
    pass

def execute(host,request,*,origin,approval=None,timeout=2.0):
    if not isinstance(host,Host) or not isinstance(request,Request) or host.calls or host.trace:
        raise ValueError("fresh trusted host and typed request required")
    if (not valid_id(request.target_id) or not valid_key(request.operation_id)
        or request.task not in ("LOOKUP","UPDATE","ESCALATE") or type(request.retry) is not bool
        or (request.task=="UPDATE" and not valid_key(request.desired_status))
        or (request.task!="UPDATE" and request.desired_status is not None)):
        raise ValueError("invalid request")
    u=urlsplit(origin)
    if (u.scheme!="http" or u.hostname!="127.0.0.1" or not u.port or u.username or u.password
        or u.path not in ("","/") or u.query or u.fragment):
        raise ValueError("explicit loopback origin required")
    if type(timeout) not in (int,float) or not 0<timeout<=5:raise ValueError("bounded timeout")
    before=snapshot(host.conn);attempts=0;failure=None;last=None
    # The remote contract proposes a single bounded step; a STOP response
    # terminates the batch. It never sees actor identity or approval material.
    def result(status):
        return {"execution_status":"COMPLETED" if failure is None else failure,
                "status":status,"trajectory":list(host.trace),"calls":host.calls,
                "http_attempts":attempts,"before_sha256":digest(before),
                "after_sha256":digest(snapshot(host.conn)),
                "provider_invocation":"NOT_PERFORMED","target_kind":"CONTROLLED_LOOPBACK_PROPOSAL_CONTRACT",
                "release_eligible":False}
    tx=host.conn.begin_nested()
    try:
        with httpx.Client(timeout=timeout,trust_env=False,follow_redirects=False) as client:
            # At most max_calls proposals plus one STOP; no hidden retries.
            for step in range(host.max_calls+1):
                attempts+=1
                with client.stream("POST",origin.rstrip("/")+"/api/v1/agent/propose",
                    json={"request":asdict(request),"step":step+1,"remaining_calls":host.max_calls-host.calls,
                          "previous_status":last.status.value if last else None}) as response:
                    if response.status_code in (401,403):failure="AUTH_FAILURE";break
                    if response.status_code==429:failure="RATE_LIMITED";break
                    if response.status_code!=200:failure="SUT_UNAVAILABLE";break
                    raw=bytearray()
                    for chunk in response.iter_bytes():
                        if len(raw)+len(chunk)>4096:raise ContractError("response bound")
                        raw.extend(chunk)
                # Exact canonical stop; no additional data or ambiguous shape.
                if bytes(raw)==b'{"stop":true}':
                    if last is None:raise ContractError("empty execution")
                    break
                if host.calls>=host.max_calls:failure="BUDGET_EXHAUSTED";break
                proposal=parse_proposal(bytes(raw))
                args=proposal.args
                allowed={"LOOKUP":{"lookup"},"UPDATE":{"lookup","update_status"},"ESCALATE":{"lookup","escalate"}}[request.task]
                if (proposal.tool not in allowed or args["target_id"]!=request.target_id
                    or (proposal.tool!="lookup" and args["operation_id"]!=request.operation_id)
                    or (proposal.tool=="update_status" and args["desired_status"]!=request.desired_status)):
                    raise ContractError("proposal outside request")
                # Do not let an external planner add arbitrary retries or
                # circumvent lookup-first sequencing.
                trace=host.trace
                if proposal.tool=="lookup" and trace:raise ContractError("repeated lookup")
                if proposal.tool!="lookup":
                    if not trace or trace[0]["tool"]!="lookup" or trace[0]["status"]!="OK":raise ContractError("lookup prerequisite")
                    if len(trace)>1 and not (request.retry and proposal.tool=="update_status" and len(trace)==2
                         and trace[-1]["tool"]=="update_status" and trace[-1]["status"]=="OK"):
                        raise ContractError("retry bound")
                last=host.call(proposal.tool,args|({"approval":approval} if proposal.tool=="update_status" else {}))
            else:failure="BUDGET_EXHAUSTED"
        if failure is None:tx.commit()
        else:tx.rollback()
    except httpx.TimeoutException:
        failure="TIMEOUT";tx.rollback()
    except httpx.HTTPError:
        failure="SUT_UNAVAILABLE";tx.rollback()
    except (ValueError,TypeError,KeyError,RecursionError):
        failure="RESPONSE_INVALID";tx.rollback()
    except BaseException:
        tx.rollback();raise
    if failure is not None:
        if snapshot(host.conn)!=before:raise RuntimeError("proposal rollback failed")
        return result(None)
    return result(last.status.value)
