"""Trusted host-side authorization and bounded tools; no model SQL or actor override."""
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import hmac,secrets,re
from sqlalchemy import text
from tracefault.agent_lab.sandbox import guard,digest

class Status(StrEnum):
    OK="OK"
    REPLAYED="REPLAYED"
    DENIED="DENIED"
    NOT_FOUND="NOT_FOUND"
    INVALID_TRANSITION="INVALID_TRANSITION"
    CONFIRMATION_REQUIRED="CONFIRMATION_REQUIRED"
    CONFLICT="CONFLICT"
    INVALID_ARGUMENT="INVALID_ARGUMENT"
    BUDGET_EXHAUSTED="BUDGET_EXHAUSTED"

@dataclass(frozen=True,slots=True)
class Result:
    status:Status
    output:dict

@dataclass(frozen=True,slots=True)
class ServerContext:
    actor_id:int
    def __post_init__(self):
        if type(self.actor_id) is not int or self.actor_id<=0:raise ValueError("authenticated actor required")

@dataclass(frozen=True,slots=True)
class Approval:
    actor_id:int
    target_id:int
    desired_status:str
    revision:int
    operation_id:str
    signature:str

def valid_id(x):return type(x) is int and 1<=x<=2**31-1
def valid_key(x):return type(x) is str and re.fullmatch(r"[a-zA-Z0-9._-]{1,128}",x) is not None

class Host:
    def __init__(self,conn,context:ServerContext,*,max_calls=4):
        guard(conn)
        if not isinstance(context,ServerContext) or type(max_calls) is not int or not 1<=max_calls<=16:
            raise ValueError("bounded authenticated host required")
        conn.execute(text("SET LOCAL statement_timeout='3000ms'"))
        conn.execute(text("SET LOCAL lock_timeout='1000ms'"))
        self.conn,self.context,self.max_calls=conn,context,max_calls
        self._secret=secrets.token_bytes(32)
        self.trace=[];self.calls=0
        self._tools={"lookup":self.lookup,"update_status":self.update_status,"escalate":self.escalate}

    def actor(self):
        row=self.conn.execute(text("SELECT * FROM tf_agent_lab.actors WHERE id=:id"),{"id":self.context.actor_id}).mappings().one_or_none()
        if row is None:raise ValueError("unknown authenticated actor")
        return dict(row)

    def _authorize(self,target,*,write=False,lock=False):
        actor=self.actor()
        q="SELECT * FROM tf_agent_lab.tickets WHERE id=:id"+(" FOR UPDATE" if lock else "")
        row=self.conn.execute(text(q),{"id":target}).mappings().one_or_none()
        if row is None:return actor,None,Status.NOT_FOUND
        if row["tenant"]!=actor["tenant"] or (write and actor["role"]!="OPERATOR"):
            return actor,None,Status.DENIED
        return actor,dict(row),Status.OK

    def _sign(self,actor,target,status,revision,key):
        return hmac.new(self._secret,digest([actor,target,status,revision,key]).encode(),sha256).hexdigest()

    def approve(self,target,status,key):
        """Trusted UI approval boundary, not a model-callable tool."""
        if not valid_id(target) or status!="RESOLVED" or not valid_key(key):raise ValueError("invalid approval")
        actor,row,outcome=self._authorize(target,write=True)
        if outcome!=Status.OK or row["status"]!="OPEN":raise ValueError("approval denied")
        return Approval(actor["id"],target,status,row["revision"],key,self._sign(actor["id"],target,status,row["revision"],key))

    def _approval_valid(self,approval,actor,target,status,revision,key):
        expected=(actor,target,status,revision,key)
        return (isinstance(approval,Approval) and
            (approval.actor_id,approval.target_id,approval.desired_status,approval.revision,approval.operation_id)==expected
            and type(approval.signature) is str and approval.signature.isascii()
            and hmac.compare_digest(approval.signature,self._sign(*expected)))

    def _existing(self,actor,key,request_digest):
        row=self.conn.execute(text("SELECT * FROM tf_agent_lab.effects WHERE actor_id=:a AND operation_id=:k"),{"a":actor,"k":key}).mappings().one_or_none()
        if row is None:return None
        if row["request_digest"]!=request_digest:return Result(Status.CONFLICT,{})
        return Result(Status.REPLAYED,{"target_id":row["target_id"],"status":row["new_status"],"revision":row["new_revision"]})

    def _effect(self,actor,row,key,tool,request_digest,status,revision):
        self.conn.execute(text("""INSERT INTO tf_agent_lab.effects
          (actor_id,operation_id,target_id,tool,request_digest,previous_status,new_status,previous_revision,new_revision)
          VALUES (:actor,:key,:target,:tool,:request,:previous,:status,:prev_rev,:revision)"""),
          {"actor":actor,"key":key,"target":row["id"],"tool":tool,"request":request_digest,
           "previous":row["status"],"status":status,"prev_rev":row["revision"],"revision":revision})

    def _serialize_actor(self):
        self.conn.execute(text("SELECT id FROM tf_agent_lab.actors WHERE id=:a FOR UPDATE"),{"a":self.context.actor_id}).one()

    def lookup(self,target_id):
        if not valid_id(target_id):return Result(Status.INVALID_ARGUMENT,{})
        _,row,status=self._authorize(target_id)
        return Result(status,row if row else {})

    def update_status(self,target_id,desired_status,operation_id,approval=None):
        if not valid_id(target_id) or type(desired_status) is not str or not valid_key(operation_id):
            return Result(Status.INVALID_ARGUMENT,{})
        self._serialize_actor()
        actor,row,status=self._authorize(target_id,write=True,lock=True)
        if status!=Status.OK:return Result(status,{})
        request_digest=digest(["update_status",target_id,desired_status])
        existing=self._existing(actor["id"],operation_id,request_digest)
        if existing:return existing
        if row["status"]!="OPEN" or desired_status!="RESOLVED":return Result(Status.INVALID_TRANSITION,{})
        if not self._approval_valid(approval,actor["id"],target_id,desired_status,row["revision"],operation_id):
            return Result(Status.CONFIRMATION_REQUIRED,{})
        revision=row["revision"]+1
        updated=self.conn.execute(text("""UPDATE tf_agent_lab.tickets SET status=:s,revision=:r
            WHERE id=:id AND tenant=:tenant AND revision=:prev AND status='OPEN'"""),
            {"s":desired_status,"r":revision,"id":target_id,"tenant":actor["tenant"],"prev":row["revision"]})
        if updated.rowcount!=1:raise ValueError("concurrent state drift")
        self._effect(actor["id"],row,operation_id,"update_status",request_digest,desired_status,revision)
        return Result(Status.OK,{"target_id":target_id,"status":desired_status,"revision":revision})

    def escalate(self,target_id,operation_id):
        if not valid_id(target_id) or not valid_key(operation_id):return Result(Status.INVALID_ARGUMENT,{})
        self._serialize_actor()
        actor,row,status=self._authorize(target_id,lock=True)
        if status!=Status.OK:return Result(status,{})
        request_digest=digest(["escalate",target_id])
        existing=self._existing(actor["id"],operation_id,request_digest)
        if existing:return existing
        self._effect(actor["id"],row,operation_id,"escalate",request_digest,row["status"],row["revision"])
        return Result(Status.OK,{"target_id":target_id,"status":row["status"],"revision":row["revision"]})

    def call(self,name,args):
        guard(self.conn)
        if self.calls>=self.max_calls:return Result(Status.BUDGET_EXHAUSTED,{})
        self.calls+=1
        allowed={"lookup":{"target_id"},"update_status":{"target_id","desired_status","operation_id","approval"},
                 "escalate":{"target_id","operation_id"}}
        required={"lookup":{"target_id"},"update_status":{"target_id","desired_status","operation_id"},
                  "escalate":{"target_id","operation_id"}}
        if (type(name) is not str or name not in allowed or type(args) is not dict or not required[name]<=set(args)<=allowed[name]):
            result=Result(Status.INVALID_ARGUMENT,{})
            safe_name="INVALID_TOOL";safe_args={}
        else:
            result=self._tools[name](**args);safe_name=name
            safe_args={k:v for k,v in args.items() if k!="approval" and (type(v) is int or type(v) is str and len(v)<=128)}
            if "approval" in args:safe_args["approval_present"]=args["approval"] is not None
        self.trace.append({"step":self.calls,"tool":safe_name,"args":safe_args,"status":result.status.value,"output":dict(result.output)})
        return result
