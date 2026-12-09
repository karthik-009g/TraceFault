"""Reserve conservative cost/token upper bounds before invocation.

Unknown usage stays reserved; only actual measured usage settles. This
internal gateway requires a provider adapter to supply verified upper bounds.
"""
from decimal import Decimal, ROUND_FLOOR
from sqlalchemy import select,func,case
from tracefault.db.models import tables as t
from tracefault.db.repository import atomic
from tracefault.execution import jobs

class BudgetExceeded(RuntimeError): pass

def _integer(x,positive=False):
    if type(x) is not int or x< int(positive) or x>10**15:
        raise ValueError("invalid budget amount")
    return x

@atomic
def configure(conn,project_id,provider,cost_limit_micros,token_limit):
    """Trusted administrative bootstrap, not a public user operation."""
    conn.execute(t["provider_budgets"].insert().values(project_id=project_id,provider=provider,
        cost_limit_micros=_integer(cost_limit_micros),token_limit=_integer(token_limit)))

def _pool(conn,lease,provider):
    _,run,_=jobs._fence(conn,lease)
    if run["status"]!="RUNNING" or run["mode"]!="LIVE" or run["manifest"]["runtime"].get("provider")!=provider:
        raise BudgetExceeded("provider calls require matching running LIVE lease")
    b=t["provider_budgets"]
    row=conn.execute(select(b).where(b.c.project_id==lease.project_id,b.c.provider==provider).with_for_update()).mappings().one_or_none()
    if row is None: raise BudgetExceeded("provider budget not configured")
    return run,row

def _totals(conn,filters):
    r=t["usage_reservations"]
    return conn.execute(select(
        func.coalesce(func.sum(case((r.c.status=="RESERVED",r.c.reserved_micros),else_=r.c.actual_micros)),0),
        func.coalesce(func.sum(case((r.c.status=="RESERVED",r.c.reserved_tokens),else_=r.c.actual_tokens)),0),
        func.count().filter(r.c.status=="OVERRUN")).where(*filters)).one()

@atomic
def reserve(conn,lease,provider,call_id,max_cost_micros,max_tokens):
    cost=_integer(max_cost_micros);tokens=_integer(max_tokens,True)
    run,pool=_pool(conn,lease,provider)
    r=t["usage_reservations"]
    if conn.scalar(select(r.c.call_id).where(r.c.run_id==lease.run_id,r.c.call_id==call_id)) is not None:
        raise BudgetExceeded("duplicate call identity: do not reinvoke")
    total,used,over=_totals(conn,[r.c.project_id==lease.project_id,r.c.provider==provider])
    run_total,_,run_over=_totals(conn,[r.c.run_id==lease.run_id])
    run_limit=int((Decimal(str(run["manifest"]["runtime"]["budget_usd"]))*1000000).to_integral_value(rounding=ROUND_FLOOR))
    if over or run_over or total+cost>pool["cost_limit_micros"] or used+tokens>pool["token_limit"] or run_total+cost>run_limit:
        raise BudgetExceeded("cost/token budget exhausted or prior overrun")
    conn.execute(r.insert().values(run_id=lease.run_id,project_id=lease.project_id,provider=provider,call_id=call_id,
        reserved_micros=cost,reserved_tokens=tokens,status="RESERVED"))
    return call_id

@atomic
def settle(conn,lease,provider,call_id,actual_cost_micros,actual_tokens):
    cost=_integer(actual_cost_micros);tokens=_integer(actual_tokens)
    _pool(conn,lease,provider)
    r=t["usage_reservations"]
    row=conn.execute(select(r).where(r.c.run_id==lease.run_id,r.c.call_id==call_id,r.c.provider==provider).with_for_update()).mappings().one()
    if row["status"]!="RESERVED":
        if (row["actual_micros"],row["actual_tokens"])!=(cost,tokens): raise BudgetExceeded("conflicting settlement")
        return row["status"]
    status="OVERRUN" if cost>row["reserved_micros"] or tokens>row["reserved_tokens"] else "SETTLED"
    conn.execute(r.update().where(r.c.run_id==lease.run_id,r.c.call_id==call_id).values(actual_micros=cost,actual_tokens=tokens,status=status))
    return status
