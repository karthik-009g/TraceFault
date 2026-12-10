"""Independent Python seed-row labels. Never executes candidate or reference SQL."""
from collections import Counter,defaultdict
from datetime import datetime,timezone
from decimal import Decimal
from hashlib import sha256
import json
from tracefault.sql_lab.intents import Family as F,LabeledCase,Expected
from tracefault.sql_lab.catalog import intents
from tracefault.sql_lab.seeds import rows,SNAPSHOTS
from tracefault.sql_lab.registry import expected_digest

def total(values):
    values=list(values)
    return sum(values,Decimal(0)) if values else None
def normalized(result):
    return tuple(tuple(format(v,".2f") if isinstance(v,Decimal) else v for v in row) for row in result)
def label(intent,snapshot):
    d={k:[r for r in v if r.get("tenant_id",r["id"])==intent.tenant_id] for k,v in rows(snapshot).items()}
    products=d["products"];orders=d["orders"];items=d["order_items"];customers=d["customers"];employees=d["employees"]
    payments=d["payments"];refunds=d["refunds"];p=intent.parameter;f=intent.family
    pr={r["id"]:r for r in products};o={r["id"]:r for r in orders}
    if f in (F.GT,F.GE,F.LT):
        pred={F.GT:lambda x:x>p,F.GE:lambda x:x>=p,F.LT:lambda x:x<p}[f]
        out=[(r["id"],r["price"]) for r in products if r["price"] is not None and pred(r["price"])]
    elif f==F.CATEGORY: out=[(r["id"],r["category"]) for r in products if r["category"]==p]
    elif f==F.TOP: out=sorted(((r["id"],r["price"]) for r in products if r["price"] is not None),key=lambda x:(-x[1],x[0]))[:p]
    elif f==F.COMMISSION:
        pred={"missing":lambda x:x is None,"zero":lambda x:x==0,"positive":lambda x:x is not None and x>0,"known":lambda x:x is not None}[p]
        out=[(r["id"],r["commission"]) for r in employees if pred(r["commission"])]
    elif f==F.SALARY: out=[(r["id"],r["salary"]) for r in employees if r["salary"]>p]
    elif f==F.CUSTOMER_COUNT:
        counts=Counter(r["customer_id"] for r in orders if r["status"]==p)
        out=[(r["id"],counts[r["id"]]) for r in customers]
    elif f in (F.ORDER_WINDOW,F.FULFILLED_WINDOW):
        w=intent.window
        out=[(r["id"],) for r in orders if r[w.source] is not None and w.start_utc<=r[w.source]<w.end_utc]
    elif f==F.STATUS_TOTAL:
        chosen=[r for r in orders if r["status"]==p];out=[(len(chosen),total(r["total"] for r in chosen))]
    elif f==F.CATEGORY_QUANTITY: out=[(sum(r["quantity"] for r in items if pr[r["product_id"]]["category"]==p),)]
    elif f==F.CATEGORY_REVENUE:
        sums=defaultdict(lambda:Decimal(0))
        for r in items:
            if o[r["order_id"]]["status"]==p: sums[pr[r["product_id"]]["category"]]+=r["quantity"]*r["unit_price"]
        out=sorted(sums.items(),key=lambda x:(x[0] is None,x[0] or ""))
    elif f==F.ITEM_COUNTS:
        selected=[r for r in items if r["order_id"]==p];out=[(len(selected),len({r["product_id"] for r in selected}))]
    elif f in (F.PAYMENT_TOTAL,F.NET_PAYMENT):
        selected=[r for r in payments if r["order_id"]==p and r["status"]=="settled"]
        gross=total(r["amount"] for r in selected)
        if f==F.PAYMENT_TOTAL: out=[(len(selected),gross)]
        else:
            ids={r["id"] for r in selected}
            out=[((gross or Decimal(0))-sum((r["amount"] for r in refunds if r["payment_id"] in ids),Decimal(0)),)]
    elif f==F.HAVING:
        counts=Counter(r["customer_id"] for r in orders);out=sorted((k,v) for k,v in counts.items() if v>p)
    elif f==F.RANK:
        sums=defaultdict(lambda:Decimal(0))
        for r in orders: sums[r["customer_id"]]+=r["total"]
        out=[]
        for k,v in sums.items():
            rank=1+sum(x>v for x in sums.values())
            if rank<=p: out.append((k,v,rank))
        out.sort(key=lambda r:(r[2],r[0]))
    elif f==F.INACTIVE:
        cutoff=datetime.fromisoformat(p).replace(tzinfo=timezone.utc);last={}
        for r in orders:
            k=r["customer_id"];last[k]=max(last.get(k,r["order_date"]),r["order_date"])
        out=[(k,) for k,v in sorted(last.items()) if v<cutoff]
    elif f==F.MONTHLY:
        groups=defaultdict(list)
        for r in orders:
            if r["status"]==p: groups[r["order_date"].astimezone(timezone.utc).strftime("%Y-%m")].append(r["total"])
        out=[(k,len(v),total(v)) for k,v in sorted(groups.items())]
    else: raise ValueError("clarification has no SQL result")
    if f in (F.ORDER_WINDOW,F.FULFILLED_WINDOW): out.sort()
    return normalized(out)

def dataset():
    return tuple(LabeledCase(id=id,intent=intent,expected=tuple(Expected(snapshot=s,seed_sha256=expected_digest(s),rows=label(intent,s))
        for s in SNAPSHOTS) if intent.decision=="ANSWER" else ()) for id,intent in intents())

def canonical(cases):
    return b"".join(json.dumps(c.model_dump(mode="json"),sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()+b"\n" for c in cases)
def digest(cases): return sha256(canonical(cases)).hexdigest()
