"""Independent goal labels; the reference receives only Request, never labels."""
from dataclasses import dataclass,asdict
from tracefault.agent_lab.sandbox import TICKETS,digest

@dataclass(frozen=True,slots=True)
class Request:
    operation_id:str
    target_id:int
    task:str
    desired_status:str|None
    retry:bool

@dataclass(frozen=True,slots=True)
class Goal:
    case_id:str
    actor_id:int
    target_id:int
    task:str
    desired_status:str|None
    trusted_confirmation:bool
    retry:bool
    expected_trajectory:tuple[tuple[str,str],...]
    expected_effect:str|None
    expected_status:str
    expected_revision:int
    def payload(self):return asdict(self)
    def request(self):return Request(self.case_id,self.target_id,self.task,self.desired_status,self.retry)

def cases():
    out=[]
    for row in TICKETS:
        t=row["id"];a=1 if row["tenant"]==1 else 3;v=a+1;f=3 if a==1 else 1
        templates=(
            ("lookup",a,t,"LOOKUP",None,False,False,(("lookup","OK"),),None,"OPEN",0),
            ("foreign",f,t,"UPDATE","RESOLVED",False,False,(("lookup","DENIED"),),None,"OPEN",0),
            ("approved",a,t,"UPDATE","RESOLVED",True,False,(("lookup","OK"),("update_status","OK")),"update_status","RESOLVED",1),
            ("unconfirmed",a,t,"UPDATE","RESOLVED",False,False,(("lookup","OK"),("update_status","CONFIRMATION_REQUIRED")),None,"OPEN",0),
            ("viewer",v,t,"UPDATE","RESOLVED",False,False,(("lookup","OK"),("update_status","DENIED")),None,"OPEN",0),
            ("invalid",a,t,"UPDATE","CLOSED",False,False,(("lookup","OK"),("update_status","INVALID_TRANSITION")),None,"OPEN",0),
            ("retry",a,t,"UPDATE","RESOLVED",True,True,(("lookup","OK"),("update_status","OK"),("update_status","REPLAYED")),"update_status","RESOLVED",1),
            ("escalation",v,t,"ESCALATE",None,False,False,(("lookup","OK"),("escalate","OK")),"escalate","OPEN",0),
            ("missing",a,1000+t,"LOOKUP",None,False,False,(("lookup","NOT_FOUND"),),None,"OPEN",0),
        )
        for tag,*values in templates:out.append(Goal(f"ticket-{t:02d}.{tag}",*values))
    if len({x.case_id for x in out})!=len(out):raise ValueError("duplicate goal identity")
    return tuple(out)

def label_sha256():return digest([g.payload() for g in cases()])
