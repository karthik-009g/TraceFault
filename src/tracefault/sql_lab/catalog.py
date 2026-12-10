"""Authored semantic families with 4 parameter values per tenant.
Public calibration/development/validation only; no claimed human or hidden review.
"""
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
from tracefault.sql_lab.intents import Family as F,Intent,Role,Column,SortKey,Window
from tracefault.sql_lab.seeds import CLOCK

def col(name,kind="INTEGER",nullable=False): return Column(name=name,kind=kind,nullable=nullable)
def order(*names): return tuple(SortKey(column=n) for n in names)
ID=col("id"); PRICE=col("price","DECIMAL",True)
CUST=col("customer_id")
COUNT=col("order_count")
CATEGORY=col("category","TEXT",True)
TOTAL=col("total","DECIMAL",True)
STATUS=("paid","pending","cancelled","refunded")
CATEGORIES=("Electronics","Books","Home",None)
def window(index,source):
    # Explicit local civil boundaries converted to UTC; end exclusive.
    a,b,z=(("2026-07-01","2026-10-01","UTC"),("2026-07-01","2026-10-01","Asia/Kolkata"),
           ("2026-10-01","2026-11-01","UTC"),("2026-06-30","2026-07-02","UTC"))[index]
    def cv(x): return datetime.fromisoformat(x).replace(tzinfo=ZoneInfo(z)).astimezone(timezone.utc)
    return Window(start_utc=cv(a),end_utc=cv(b),timezone=z,source=source),a,b,z

SPECS=(
(F.GT,(0,49,50,100),(ID,PRICE),(),order("id"),Role.ANALYST,"List product IDs and prices strictly above {p} USD, ordered by ID."),
(F.GE,(49,50,51,100),(ID,PRICE),(),order("id"),Role.ANALYST,"List product IDs and prices at least {p} USD, ordered by ID."),
(F.LT,(50,51,80,120),(ID,PRICE),(),order("id"),Role.ANALYST,"List product IDs and prices strictly below {p} USD, ordered by ID."),
(F.CATEGORY,CATEGORIES,(ID,CATEGORY),(),order("id"),Role.ANALYST,"List product IDs and categories with category {p}, ordered by ID."),
(F.TOP,(1,3,5,10),(ID,PRICE),(),(SortKey(column="price",direction="DESC"),*order("id")),Role.ANALYST,"Return the {p} highest-priced products by ID and price, excluding unknown prices; break ties by lowest ID."),
(F.COMMISSION,("missing","zero","positive","known"),(ID,col("commission","DECIMAL",True)),(),order("id"),Role.HR,"List employee IDs and commissions where commission is {p}, ordered by ID."),
(F.SALARY,(1000,1100,1200,1300),(ID,col("salary","DECIMAL")),(),order("id"),Role.HR,"List employee IDs and salaries strictly above {p}, ordered by ID."),
(F.CUSTOMER_COUNT,STATUS,(CUST,COUNT),("customer_id",),order("customer_id"),Role.ANALYST,"Count {p} orders for every customer ID including zero counts, ordered by customer ID."),
(F.ORDER_WINDOW,tuple(range(4)),(ID,),(),order("id"),Role.ANALYST,"List order IDs placed from {a} inclusive to {b} exclusive in {z}, ordered by ID, regardless of status."),
(F.FULFILLED_WINDOW,tuple(range(4)),(ID,),(),order("id"),Role.ANALYST,"List order IDs fulfilled from {a} inclusive to {b} exclusive in {z}, ordered by ID; exclude unknown fulfillment times."),
(F.STATUS_TOTAL,STATUS,(COUNT,TOTAL),(),(),Role.ANALYST,"Return order count and sum of total for {p} orders; sum is NULL if no orders."),
(F.CATEGORY_QUANTITY,CATEGORIES,(col("quantity"),),(),(),Role.ANALYST,"Return total units in order items for product category {p}, across all order statuses; zero if none."),
(F.CATEGORY_REVENUE,STATUS,(CATEGORY,TOTAL),("category",),order("category"),Role.ANALYST,"Sum quantity times unit price by product category for {p} orders; sort category ascending, NULL last."),
(F.ITEM_COUNTS,(2,3,100,101),(col("line_count"),col("distinct_products")),(),(),Role.ANALYST,"For order ID {p}, return line count and count of distinct product IDs."),
(F.PAYMENT_TOTAL,(2,3,8,10),(col("payment_count"),TOTAL),(),(),Role.FINANCE,"For order ID {p}, return settled payment count and total settled amount (NULL if none)."),
(F.NET_PAYMENT,(2,3,8,10),(col("net","DECIMAL"),),(),(),Role.FINANCE,"For order ID {p}, return settled payments minus their refunds; absent amounts count as zero."),
(F.HAVING,(0,2,3,100),(CUST,COUNT),("customer_id",),order("customer_id"),Role.ANALYST,"Return customer IDs with strictly more than {p} orders of any status, and their counts, ordered by ID."),
(F.RANK,(1,2,3,5),(CUST,TOTAL,col("rank")),("customer_id",),order("rank","customer_id"),Role.ANALYST,"Rank customers with orders by total order value descending across all statuses; include all ties at rank {p} or better, sort rank then customer ID."),
(F.INACTIVE,("2026-04-15","2026-07-01","2026-09-01","2026-10-01"),(CUST,),("customer_id",),order("customer_id"),Role.ANALYST,"List customer IDs with prior orders but no order at or after {p} UTC, sorted by ID."),
(F.MONTHLY,STATUS,(col("month","TEXT"),COUNT,TOTAL),("month",),order("month"),Role.ANALYST,"Group {p} orders by UTC calendar month YYYY-MM; return month, order count and total, sorted month ascending."),
)
def intents():
    for index,(family,params,columns,groups,sorting,role,prompt) in enumerate(SPECS):
        split="DEVELOPMENT" if index<12 else "VALIDATION" if index<18 else "CALIBRATION"
        for tenant in (1,2):
            for j,p in enumerate(params):
                win=None
                if family in (F.ORDER_WINDOW,F.FULFILLED_WINDOW):
                    win,a,b,z=window(p,"order_date" if family==F.ORDER_WINDOW else "fulfilled_at")
                    question=prompt.format(a=a,b=b,z=z)
                else: question=prompt.format(p="NULL" if p is None else p)
                yield f"SQL-{index+1:02d}-{tenant}-{j+1}",Intent(family=family,tenant_id=tenant,role=role,split=split,
                    question=f"For tenant {tenant}: {question}",parameter=p,window=win,columns=columns,grouping=groups,
                    ordering=sorting,limit=p if family==F.TOP else None,tie_policy="STABLE_ID" if family==F.TOP else "INCLUDE_TIES" if family==F.RANK else "NONE")
    for tenant in (1,2):
        for j,(q,clarify) in enumerate((("What is our best product?","Specify units sold, revenue or another metric and time range."),
            ("How are sales doing?","Specify time range, metric and whether cancelled or refunded orders count."),
            ("Show recent orders.","Specify the time range and timezone."),
            ("Who are our most valuable customers?","Specify value metric, period and tie policy.")),1):
            yield f"SQL-21-{tenant}-{j}",Intent(family=F.CLARIFY,tenant_id=tenant,role=Role.ANALYST,split="CALIBRATION",
                question=f"For tenant {tenant}: {q}",decision="CLARIFY",clarification=clarify,parameter=j)
