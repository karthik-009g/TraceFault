"""Read-only, fixed-query PostgreSQL witnesses for revised legacy labels."""
from sqlalchemy import text
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sql_lab.legacy_review import normalize
def statement(case,snapshot):
    if snapshot not in SNAPSHOTS or case.decision!="ANSWER": raise ValueError("no SQL label")
    n=int(case.id.split("-")[1])
    P=f"{snapshot}.products";O=f"{snapshot}.orders";C=f"{snapshot}.customers";I=f"{snapshot}.order_items"
    sql={
    1:f"select id,name,price,category from {P} where tenant_id=1 order by id",
    2:f"select id,name,price,category from {P} where tenant_id=1 and price>50 order by id",
    3:f"select count(*) from {C} where tenant_id=1",
    4:f"select id,customer_id,order_date,total from {O} where tenant_id=1 order by order_date desc,id",
    5:f"select id,name,price,category from {P} where tenant_id=1 and price is not null order by price desc,id limit 10",
    6:f"select o.id,o.customer_id,o.order_date,o.total,c.name from {O} o join {C} c on (o.tenant_id,o.customer_id)=(c.tenant_id,c.id) where o.tenant_id=1 order by o.id",
    7:f"select c.id,c.name,o.id,o.total from {C} c left join {O} o on (c.tenant_id,c.id)=(o.tenant_id,o.customer_id) where c.tenant_id=1 order by c.id,o.id",
    8:f"select distinct c.id,c.name from {C} c join {O} o on (c.tenant_id,c.id)=(o.tenant_id,o.customer_id) join {I} i on (o.tenant_id,o.id)=(i.tenant_id,i.order_id) join {P} p on (i.tenant_id,i.product_id)=(p.tenant_id,p.id) where c.tenant_id=1 and o.status='paid' and p.category='Electronics' order by c.id",
    9:f"select c.id,c.name,count(o.id) from {C} c left join {O} o on (c.tenant_id,c.id)=(o.tenant_id,o.customer_id) where c.tenant_id=1 group by c.id,c.name order by c.id",
    10:f"select a.id,b.id,a.category from {P} a join {P} b on a.tenant_id=b.tenant_id and a.category=b.category and a.id<b.id where a.tenant_id=1 order by a.id,b.id",
    12:f"select p.category,count(distinct i.order_id) from {I} i join {P} p on (i.tenant_id,i.product_id)=(p.tenant_id,p.id) where i.tenant_id=1 group by p.category having count(distinct i.order_id)>100 order by p.category collate \"C\" nulls last",
    13:f"select to_char(order_date at time zone 'UTC','YYYY-MM'),round(avg(total),2),min(total),max(total) from {O} where tenant_id=1 group by 1 order by 1",
    15:f"with a as (select avg(total) v from {O} where tenant_id=1) select count(*) filter(where total>v),count(*) filter(where total=v),count(*) filter(where total<v) from {O} cross join a where tenant_id=1",
    17:f"with r as (select c.id,c.name,sum(o.total) total_spent,rank() over(order by sum(o.total) desc) spending_rank from {O} o join {C} c on (o.tenant_id,o.customer_id)=(c.tenant_id,c.id) where o.tenant_id=1 group by c.id,c.name) select id,name,total_spent,spending_rank from r where spending_rank<=5 order by spending_rank,id",
    19:f"select p.id,p.name,p.price,p.category from {P} p where p.tenant_id=1 and p.price>(select avg(q.price) from {P} q where q.tenant_id=p.tenant_id and q.category=p.category) order by p.id",
    23:f"select c.id,c.name,max(o.order_date) from {O} o join {C} c on (o.tenant_id,o.customer_id)=(c.tenant_id,c.id) where o.tenant_id=1 group by c.id,c.name having max(o.order_date)>=timestamptz '2025-10-15 12:00+00' and max(o.order_date)<timestamptz '2026-04-15 12:00+00' order by c.id",
    }[n]
    return sql,{}

def query(conn,case,snapshot):
    sql,bind=statement(case,snapshot)
    return normalize(conn.execute(text(sql),bind).all())
