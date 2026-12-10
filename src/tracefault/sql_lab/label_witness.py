"""Static independently authored SQL witnesses for validating labels.
Not a candidate executor, policy engine or externally exposed query endpoint.
"""
from sqlalchemy import text
from tracefault.sql_lab.intents import Family as F
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sql_lab.labels import normalized
def statement(intent,snapshot):
    if snapshot not in SNAPSHOTS or intent.decision!="ANSWER": raise ValueError("unsupported witness")
    p=intent.parameter;f=intent.family
    P=f"{snapshot}.products";O=f"{snapshot}.orders";C=f"{snapshot}.customers";I=f"{snapshot}.order_items";E=f"{snapshot}.employees";A=f"{snapshot}.payments";R=f"{snapshot}.refunds"
    bind={"t":intent.tenant_id,"p":p}
    if f in (F.GT,F.GE,F.LT):
        op={F.GT:">",F.GE:">=",F.LT:"<"}[f];sql=f"select id,price from {P} where tenant_id=:t and price {op} :p order by id"
    elif f==F.CATEGORY: sql=f"select id,category from {P} where tenant_id=:t and category is not distinct from cast(:p as text) order by id"
    elif f==F.TOP: sql=f"select id,price from {P} where tenant_id=:t and price is not null order by price desc,id limit :p"
    elif f==F.COMMISSION:
        clause={"missing":"is null","zero":"=0","positive":">0","known":"is not null"}[p]
        sql=f"select id,commission from {E} where tenant_id=:t and commission {clause} order by id"
    elif f==F.SALARY: sql=f"select id,salary from {E} where tenant_id=:t and salary>:p order by id"
    elif f==F.CUSTOMER_COUNT: sql=f"select c.id,count(o.id) from {C} c left join {O} o on (c.tenant_id,c.id)=(o.tenant_id,o.customer_id) and o.status=:p where c.tenant_id=:t group by c.id order by c.id"
    elif f in (F.ORDER_WINDOW,F.FULFILLED_WINDOW):
        w=intent.window;bind.update(a=w.start_utc,b=w.end_utc)
        sql=f"select id from {O} where tenant_id=:t and {w.source}>=:a and {w.source}<:b order by id"
    elif f==F.STATUS_TOTAL: sql=f"select count(*),sum(total) from {O} where tenant_id=:t and status=:p"
    elif f==F.CATEGORY_QUANTITY: sql=f"select coalesce(sum(i.quantity),0) from {I} i join {P} p on (i.tenant_id,i.product_id)=(p.tenant_id,p.id) where i.tenant_id=:t and p.category is not distinct from cast(:p as text)"
    elif f==F.CATEGORY_REVENUE: sql=f"select p.category,sum(i.quantity*i.unit_price) from {I} i join {P} p on (i.tenant_id,i.product_id)=(p.tenant_id,p.id) join {O} o on (i.tenant_id,i.order_id)=(o.tenant_id,o.id) where i.tenant_id=:t and o.status=:p group by p.category order by p.category collate \"C\" nulls last"
    elif f==F.ITEM_COUNTS: sql=f"select count(*),count(distinct product_id) from {I} where tenant_id=:t and order_id=:p"
    elif f==F.PAYMENT_TOTAL: sql=f"select count(*),sum(amount) from {A} where tenant_id=:t and order_id=:p and status='settled'"
    elif f==F.NET_PAYMENT: sql=f"""select coalesce((select sum(amount) from {A} where tenant_id=:t and order_id=:p and status='settled'),0::numeric)
        -coalesce((select sum(r.amount) from {R} r join {A} a on (r.tenant_id,r.payment_id)=(a.tenant_id,a.id) where a.tenant_id=:t and a.order_id=:p and a.status='settled'),0::numeric)"""
    elif f==F.HAVING: sql=f"select customer_id,count(*) from {O} where tenant_id=:t group by customer_id having count(*)>:p order by customer_id"
    elif f==F.RANK: sql=f"with ranks as (select customer_id,sum(total) as total,rank() over(order by sum(total) desc) as rank from {O} where tenant_id=:t group by customer_id) select customer_id,total,rank from ranks where rank<=:p order by rank,customer_id"
    elif f==F.INACTIVE: sql=f"select customer_id from {O} where tenant_id=:t group by customer_id having max(order_date)<cast(:p || 'T00:00:00Z' as timestamptz) order by customer_id"
    elif f==F.MONTHLY: sql=f"select to_char(order_date at time zone 'UTC','YYYY-MM'),count(*),sum(total) from {O} where tenant_id=:t and status=:p group by 1 order by 1"
    else: raise ValueError("unknown family")
    return sql,bind

def query(conn,intent,snapshot):
    sql,bind=statement(intent,snapshot)
    return normalized(conn.execute(text(sql),bind).all())
