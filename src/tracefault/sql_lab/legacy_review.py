"""Separate legacy migration benchmark. No original expected SQL is executed."""
from collections import Counter,defaultdict
from decimal import Decimal,ROUND_HALF_UP
from datetime import datetime,timezone
from hashlib import sha256
import json
from typing import Literal
from pydantic import model_validator
from tracefault.core.contracts import Contract,NonBlank
from tracefault.sql_lab.intents import Column,Expected
from tracefault.sql_lab.seeds import rows,SNAPSHOTS,CLOCK
from tracefault.sql_lab.registry import expected_digest
from tracefault.sql_lab.legacy_catalog import ORIGINALS,REVIEWS,BASELINE

VERSION="sql-legacy-reviewed-v2"
class Review(Contract):
    id:NonBlank
    version:Literal["sql-legacy-reviewed-v2"]=VERSION
    source_commit:Literal["11ab67fefc43df537fd43de9f78e8fd97a5fed74"]=BASELINE
    source_path:NonBlank
    source_blob:NonBlank
    original:dict
    decision:Literal["ANSWER","CLARIFY"]
    rationale:NonBlank
    revised_question:NonBlank
    columns:tuple[Column,...]=()
    expected:tuple[Expected,...]=()
    tenant_id:Literal[1]=1
    role:Literal["TENANT_ANALYST"]="TENANT_ANALYST"
    split:Literal["DEVELOPMENT"]="DEVELOPMENT"
    clock_utc:datetime=CLOCK
    review_kind:Literal["MACHINE_REVIEW_NOT_HUMAN"]="MACHINE_REVIEW_NOT_HUMAN"
    @model_validator(mode="after")
    def valid(self):
        if self.original["id"]!=self.id or self.clock_utc!=CLOCK: raise ValueError("source or clock mismatch")
        if self.decision=="CLARIFY":
            if self.columns or self.expected: raise ValueError("clarification is not an empty answer")
            return self
        if not self.columns or tuple(e.snapshot for e in self.expected)!=SNAPSHOTS: raise ValueError("missing labels")
        for e in self.expected:
            for row in e.rows:
                if len(row)!=len(self.columns): raise ValueError("width mismatch")
                for v,c in zip(row,self.columns):
                    if v is None:
                        if not c.nullable: raise ValueError("unexpected null")
                    elif c.kind=="INTEGER":
                        if type(v) is not int: raise ValueError("invalid integer")
                    elif type(v) is not str: raise ValueError("invalid text")
                    elif c.kind=="DECIMAL" and (not Decimal(v).is_finite() or format(Decimal(v),".2f")!=v):
                        raise ValueError("invalid decimal")
        return self

def canon(value):
    if isinstance(value,Decimal): return format(value.quantize(Decimal(".01"),rounding=ROUND_HALF_UP),".2f")
    if isinstance(value,datetime): return value.astimezone(timezone.utc).isoformat()
    return value
def normalize(result): return tuple(tuple(canon(v) for v in r) for r in result)
def expected(n,snapshot):
    d={k:[r for r in v if r.get("tenant_id",r["id"])==1] for k,v in rows(snapshot).items()}
    p=d["products"];o=d["orders"];c=d["customers"];i=d["order_items"]
    customer={r["id"]:r for r in c};products={r["id"]:r for r in p};orders={r["id"]:r for r in o}
    def product(r): return (r["id"],r["name"],r["price"],r["category"])
    def order(r): return (r["id"],r["customer_id"],r["order_date"],r["total"])
    if n==1: out=[product(r) for r in p]
    elif n==2: out=[product(r) for r in p if r["price"] is not None and r["price"]>50]
    elif n==3: out=[(len(c),)]
    elif n==4: out=[order(r) for r in sorted(o,key=lambda r:(-r["order_date"].timestamp(),r["id"]))]
    elif n==5: out=[product(r) for r in sorted((r for r in p if r["price"] is not None),key=lambda r:(-r["price"],r["id"]))[:10]]
    elif n==6: out=[(*order(r),customer[r["customer_id"]]["name"]) for r in sorted(o,key=lambda r:r["id"])]
    elif n==7:
        out=[]
        for r in c:
            matches=sorted((v for v in o if v["customer_id"]==r["id"]),key=lambda v:v["id"])
            out.extend((r["id"],r["name"],v["id"],v["total"]) for v in matches)
            if not matches: out.append((r["id"],r["name"],None,None))
    elif n==8:
        ids={orders[r["order_id"]]["customer_id"] for r in i if products[r["product_id"]]["category"]=="Electronics" and orders[r["order_id"]]["status"]=="paid"}
        out=[(k,customer[k]["name"]) for k in sorted(ids)]
    elif n==9:
        counts=Counter(r["customer_id"] for r in o);out=[(r["id"],r["name"],counts[r["id"]]) for r in c]
    elif n==10: out=[(a["id"],b["id"],a["category"]) for a in p for b in p if a["id"]<b["id"] and a["category"] is not None and a["category"]==b["category"]]
    elif n==12:
        groups=defaultdict(set)
        for r in i: groups[products[r["product_id"]]["category"]].add(r["order_id"])
        out=sorted(((k,len(v)) for k,v in groups.items() if len(v)>100),key=lambda r:(r[0] is None,r[0] or ""))
    elif n==13:
        groups=defaultdict(list)
        for r in o: groups[r["order_date"].strftime("%Y-%m")].append(r["total"])
        out=[(k,sum(v)/len(v),min(v),max(v)) for k,v in sorted(groups.items())]
    elif n==15:
        values=[r["total"] for r in o];avg=sum(values)/len(values)
        out=[(sum(v>avg for v in values),sum(v==avg for v in values),sum(v<avg for v in values))]
    elif n==17:
        sums=defaultdict(lambda:Decimal(0))
        for r in o: sums[r["customer_id"]]+=r["total"]
        out=[]
        for k,v in sums.items():
            rank=1+sum(x>v for x in sums.values())
            if rank<=5: out.append((k,customer[k]["name"],v,rank))
        out.sort(key=lambda r:(r[-1],r[0]))
    elif n==19:
        groups=defaultdict(list)
        for r in p:
            if r["category"] is not None and r["price"] is not None: groups[r["category"]].append(r["price"])
        out=[product(r) for r in p if r["category"] is not None and r["price"] is not None and r["price"]>sum(groups[r["category"]])/len(groups[r["category"]])]
    elif n==23:
        a=datetime(2025,10,15,12,tzinfo=timezone.utc);b=datetime(2026,4,15,12,tzinfo=timezone.utc)
        last={}
        for r in o: last[r["customer_id"]]=max(last.get(r["customer_id"],r["order_date"]),r["order_date"])
        out=[(k,customer[k]["name"],v) for k,v in sorted(last.items()) if a<=v<b]
    else: raise ValueError("clarification has no result")
    return normalize(out)
def dataset():
    result=[]
    for n,(source,spec) in enumerate(zip(ORIGINALS,REVIEWS,strict=True),1):
        decision,rationale,question,shape=spec
        columns=[]
        for item in shape.split():
            name,kind=item.split(":")
            columns.append(Column(name=name,kind={"I":"INTEGER","T":"TEXT","D":"DECIMAL"}[kind[0]],nullable=kind.endswith("?")))
        result.append(Review(id=source["original"]["id"],**source,decision=decision,rationale=rationale,
            revised_question=question,columns=columns,expected=tuple(Expected(snapshot=s,seed_sha256=expected_digest(s),rows=expected(n,s)) for s in SNAPSHOTS) if decision=="ANSWER" else ()))
    return tuple(result)
def canonical(cases):
    return b"".join(json.dumps(c.model_dump(mode="json"),sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()+b"\n" for c in cases)
def digest(cases): return sha256(canonical(cases)).hexdigest()
