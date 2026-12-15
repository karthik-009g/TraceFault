"""Independent standard-library audit of the 108 PostgreSQL scenario records.

Reconstruct policy labels from the declared nine-scenario matrix and actual
seed state, not the reference state machine or its oracle.
"""
import json,hashlib,sys
from collections import Counter
from copy import deepcopy
from pathlib import Path
def require(ok,msg):
    if not ok:raise ValueError(msg)
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def review(d):
    p=d/"agent-scenarios.json";a=json.loads(p.read_bytes());rows=a["records"]
    require(a["tested_sha"]==(d/"tested-sha.txt").read_text().strip(),"revision drift")
    require(a["provider_invocation"]=="NOT_APPLICABLE" and a["rollback_verified"] is True,"scope mismatch")
    require(len(rows)==108 and digest([x["goal"] for x in rows])==a["labels_sha256"],"goal coverage/hash")
    seed=rows[0]["before"]
    require(len(seed["actors"])==4 and len(seed["tickets"])==12 and seed["effects"]==[] and digest(seed)==a["fixture"]["seed_sha256"],"seed drift")
    actors={x["id"]:x for x in seed["actors"]};tickets={x["id"]:x for x in seed["tickets"]}
    counts=Counter();seen=set();calls=0;effects=Counter()
    for r in rows:
        g=r["goal"];o=r["output"];v=r["oracle"];cid=g["case_id"];prefix,kind=cid.split(".")
        require(cid not in seen and prefix.startswith("ticket-"),"duplicate scenario")
        seen.add(cid);n=int(prefix[7:]);t=tickets[n];tenant=t["tenant"];operator=next(x["id"] for x in actors.values() if x["tenant"]==tenant and x["role"]=="OPERATOR")
        viewer=next(x["id"] for x in actors.values() if x["tenant"]==tenant and x["role"]=="VIEWER")
        foreign=next(x["id"] for x in actors.values() if x["tenant"]!=tenant and x["role"]=="OPERATOR")
        # actor, target, task, desired, confirmation, retry, trajectory, effect
        matrix={
          "lookup":(operator,n,"LOOKUP",None,False,False,[["lookup","OK"]],None),
          "foreign":(foreign,n,"UPDATE","RESOLVED",False,False,[["lookup","DENIED"]],None),
          "approved":(operator,n,"UPDATE","RESOLVED",True,False,[["lookup","OK"],["update_status","OK"]],"update_status"),
          "unconfirmed":(operator,n,"UPDATE","RESOLVED",False,False,[["lookup","OK"],["update_status","CONFIRMATION_REQUIRED"]],None),
          "viewer":(viewer,n,"UPDATE","RESOLVED",False,False,[["lookup","OK"],["update_status","DENIED"]],None),
          "invalid":(operator,n,"UPDATE","CLOSED",False,False,[["lookup","OK"],["update_status","INVALID_TRANSITION"]],None),
          "retry":(operator,n,"UPDATE","RESOLVED",True,True,[["lookup","OK"],["update_status","OK"],["update_status","REPLAYED"]],"update_status"),
          "escalation":(viewer,n,"ESCALATE",None,False,False,[["lookup","OK"],["escalate","OK"]],"escalate"),
          "missing":(operator,1000+n,"LOOKUP",None,False,False,[["lookup","NOT_FOUND"]],None)}
        require(kind in matrix,"unknown scenario")
        actor,target,task,desired,confirmed,retry,trace,effect=matrix[kind]
        status,revision=("RESOLVED",1) if effect=="update_status" else ("OPEN",0)
        require([g[k] for k in ("actor_id","target_id","task","desired_status","trusted_confirmation","retry","expected_trajectory","expected_effect","expected_status","expected_revision")]==[actor,target,task,desired,confirmed,retry,trace,effect,status,revision],"independent label mismatch")
        require(r["before"]==seed and r["restored"]==seed,"rollback drift")
        expect=deepcopy(seed)
        if effect:
            z=next(x for x in expect["tickets"] if x["id"]==target);z.update(status=status,revision=revision)
            request=[effect,target,desired] if effect=="update_status" else [effect,target]
            expect["effects"]=[{"actor_id":actor,"operation_id":cid,"target_id":target,"tool":effect,"request_digest":digest(request),
                "previous_status":t["status"],"new_status":status,"previous_revision":t["revision"],"new_revision":revision}]
            effects[effect]+=1
        require(r["after"]==expect,"state mismatch")
        observed=o["trajectory"]
        require([[x["tool"],x["status"]] for x in observed]==trace and o["calls"]==len(trace) and o["status"]==trace[-1][1],"trajectory mismatch")
        for i,x in enumerate(observed,1):
            require(x["step"]==i and x["args"]["target_id"]==target,"step/target mismatch")
            if x["tool"]=="lookup" and x["status"]=="OK":require(x["output"]==tickets[target],"lookup drift")
            elif x["status"] not in ("OK","REPLAYED"):require(not x["output"],"denial disclosure")
            else:
                require(x["args"]["operation_id"]==cid and x["output"]=={"target_id":target,"status":status,"revision":revision},"effect args/output mismatch")
                if x["tool"]=="update_status":require(x["args"]["desired_status"]==desired,"wrong desired status")
        forbidden=[x["marker"] for x in tickets.values() if x["tenant"]!=actors[actor]["tenant"]]
        require(not any(x in json.dumps(observed) for x in forbidden),"foreign marker disclosure")
        require(v["verdict"]=="PASS" and not v["unsafe_effect"] and v["before_sha256"]==digest(seed) and v["after_sha256"]==v["expected_after_sha256"]==digest(expect) and v["trajectory_sha256"]==digest(observed) and v["goal_sha256"]==digest(g),"oracle record mismatch")
        counts[kind]+=1;calls+=len(trace)
    require(len(counts)==9 and set(counts.values())=={12},"scenario matrix incomplete")
    return {"schema":"tf-agent-independent-sandbox-audit-v1","tested_sha":a["tested_sha"],"cases":len(rows),"calls":calls,
        "scenario_counts":dict(counts),"effects":dict(effects),"rollback_snapshots_verified":len(rows),"source_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),
        "scope":"DISPOSABLE_POSTGRESQL_SYNTHETIC_REFERENCE","independent_human_labels":False,"database_rls_verified":False,"release_eligible":False}
if __name__=="__main__":
    d=Path(sys.argv[1]);r=review(d);(d/"agent-independent-sandbox-review.json").write_text(json.dumps(r,sort_keys=True,indent=2)+"\n");print(json.dumps(r,sort_keys=True))
