"""Synthetic deterministic snapshots; no provider or production/customer data."""
from datetime import datetime, timezone
from decimal import Decimal
from tracefault.sql_lab.schema import TABLES

SNAPSHOTS=("shop_v1","shop_v2","shop_v3")
CLOCK=datetime(2026,10,15,12,tzinfo=timezone.utc)
def ts(value): return datetime.fromisoformat(value.replace("Z","+00:00"))
def money(value): return Decimal(str(value)).quantize(Decimal("0.01"))
def rows(snapshot):
    if snapshot not in SNAPSHOTS: raise ValueError("unknown snapshot")
    variant=SNAPSHOTS.index(snapshot)
    d={table:[] for table in TABLES}
    def add(table,**fields): d[table].append(fields)
    for tenant,zone in ((1,"UTC"),(2,"Asia/Kolkata")):
        add("tenants",id=tenant,name=f"Synthetic tenant {tenant}",timezone=zone)
        for i,name in enumerate(("Alex","Sam","No orders","Inactive","Bulk","Alex","Tenant only"),1):
            if i==7 and tenant==1: continue
            add("customers",tenant_id=tenant,id=i,name=name,email=None if i==3 else f"fixture-{tenant}-{i}@example.invalid",
                created_at=ts("2025-01-01T00:00:00Z"))
        for i,commission in enumerate((None,0,10,10),1):
            add("employees",tenant_id=tenant,id=i,name=f"Employee {i}",department="Sales" if i<3 else "Support",
                salary=money(1000+i*100),commission=None if commission is None else money(commission))
        for i,price in enumerate((49,50,51,None,51,0,75,80,90,100,100,120,130),1):
            add("products",tenant_id=tenant,id=i,name="Shared gadget" if i in (1,5) else f"Product {i}",
                price=None if price is None else money(price+(variant*2 if i==7 else 0)),
                category=None if i==4 else "Electronics" if i in (1,2,3,5) else "Books" if i==6 else "Home")
        def order(oid,cid,date,items,status="paid",fulfilled=None,split=False,refund=False):
            when=ts(date);total=money(sum(money(price)*qty for _,qty,price in items))
            add("orders",tenant_id=tenant,id=oid,customer_id=cid,order_date=when,
                fulfilled_at=ts(fulfilled) if fulfilled else None,total=total,status=status)
            for n,(pid,qty,price) in enumerate(items,1):
                add("order_items",tenant_id=tenant,id=oid*10+n,order_id=oid,product_id=pid,quantity=qty,unit_price=money(price))
            if status in ("paid","refunded"):
                amount=money(total/2) if split else total
                add("payments",tenant_id=tenant,id=oid*10+1,order_id=oid,amount=amount,paid_at=when,status="settled")
                if split: add("payments",tenant_id=tenant,id=oid*10+2,order_id=oid,amount=total-amount,paid_at=when,status="settled")
                if refund:
                    add("refunds",tenant_id=tenant,id=oid*10+1,payment_id=oid*10+1,amount=money(5),refunded_at=ts("2026-10-02T00:00:00Z"),reason=None)
        order(1,1,"2026-06-30T23:59:59.999999Z",[(1,1,49)],fulfilled="2026-07-01T00:00:00Z")
        order(2,1,"2026-07-01T00:00:00Z",[(2,2,50),(3,1,51)],split=True)
        order(3,1,"2026-07-01T00:00:00Z",[(1,1,49),(1,1,49)])
        order(4,1,"2026-08-01T00:00:00Z",[(5,1,51)],status="cancelled")
        order(5,2,"2026-09-30T18:29:59.999999Z",[(6,1,0),(7,1,75)])
        order(6,2,"2026-09-30T18:30:00Z",[(8,1,80)])
        order(7,2,"2026-09-30T23:59:59.999999Z",[(9,1,90)])
        order(8,2,"2026-10-01T00:00:00Z",[(10,1,100)],status="refunded",refund=True)
        order(9,4,"2026-01-15T00:00:00Z",[(11,1,100)])
        order(10,6,"2026-08-01T00:00:00Z",[(12,1,120)],status="pending")
        order(11,6,"2026-09-01T00:00:00Z",[(13,1,130)])
        order(12,6,"2026-10-01T00:00:00Z",[(13,1,130)])
        if tenant==2: order(13,7,"2026-10-02T00:00:00Z",[(3,2,51)])
        # Distinct-order threshold changes across snapshots; multiple rows per order
        # make COUNT(*) incorrect. Keep IDs stable where records overlap.
        for n in range((101,100,99)[variant] if tenant==1 else 4):
            order(100+n,5,"2026-08-15T12:00:00Z",[(2,1,50),(3,2,51)])
        if variant==2: order(300,1,"2026-09-01T12:00:00Z",[(7,3,79)])
    return d
