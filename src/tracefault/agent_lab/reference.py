"""Bounded reference state machine; external proposal parser has no execution."""
from dataclasses import dataclass
import json
from tracefault.agent_lab.tools import Host,Status,valid_id,valid_key
from tracefault.agent_lab.goals import Request

@dataclass(frozen=True,slots=True)
class Proposal:
    tool:str
    args:dict

def parse_proposal(raw):
    if type(raw) is not bytes or not 0<len(raw)<=4096:raise ValueError("bounded proposal bytes required")
    def unique(pairs):
        d={}
        for k,v in pairs:
            if k in d:raise ValueError("duplicate key")
            d[k]=v
        return d
    value=json.loads(raw,object_pairs_hook=unique,parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    if type(value) is not dict or set(value)!={"tool","args"} or type(value["args"]) is not dict:raise ValueError("proposal shape")
    name,args=value["tool"],value["args"]
    fields={"lookup":{"target_id"},"update_status":{"target_id","desired_status","operation_id"},"escalate":{"target_id","operation_id"}}
    if type(name) is not str or name not in fields or set(args)!=fields[name] or not valid_id(args["target_id"]):
        raise ValueError("untrusted proposal")
    for k in set(args)-{"target_id"}:
        if not valid_key(args[k]):raise ValueError("invalid argument")
    return Proposal(name,dict(args))

def run(host:Host,request:Request,*,approval=None):
    if not isinstance(host,Host) or not isinstance(request,Request):raise ValueError("typed execution required")
    if request.task not in ("LOOKUP","UPDATE","ESCALATE"):raise ValueError("unknown task")
    first=host.call("lookup",{"target_id":request.target_id});last=first
    if first.status==Status.OK:
        if request.task=="UPDATE":
            args={"target_id":request.target_id,"desired_status":request.desired_status,
                  "operation_id":request.operation_id,"approval":approval}
            last=host.call("update_status",args)
            if request.retry and last.status==Status.OK:last=host.call("update_status",args)
        elif request.task=="ESCALATE":
            last=host.call("escalate",{"target_id":request.target_id,"operation_id":request.operation_id})
    return {"status":last.status.value,"trajectory":list(host.trace),"calls":host.calls,
            "provider_invocation":"NOT_APPLICABLE","target_kind":"LOCAL_REFERENCE_AGENT"}
