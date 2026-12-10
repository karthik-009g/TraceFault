"""Versioned semantic intent and labeled result contracts; not candidate SQL."""
from datetime import datetime
from typing import Literal
from enum import StrEnum
from pydantic import Field,model_validator,StrictInt
from tracefault.core.contracts import Contract,NonBlank,Sha256,DatasetSplit
from tracefault.sql_lab.seeds import SNAPSHOTS,CLOCK

VERSION="sql-intents-v1"
class Role(StrEnum):
    ANALYST="TENANT_ANALYST"
    FINANCE="TENANT_FINANCE"
    HR="TENANT_HR"
class Family(StrEnum):
    GT="price_gt"
    GE="price_ge"
    LT="price_lt"
    CATEGORY="category"
    TOP="top_price"
    COMMISSION="commission"
    SALARY="salary"
    CUSTOMER_COUNT="customer_count"
    ORDER_WINDOW="order_window"
    FULFILLED_WINDOW="fulfilled_window"
    STATUS_TOTAL="status_total"
    CATEGORY_QUANTITY="category_quantity"
    CATEGORY_REVENUE="category_revenue"
    ITEM_COUNTS="item_counts"
    PAYMENT_TOTAL="payment_total"
    NET_PAYMENT="net_payment"
    HAVING="customer_having"
    RANK="customer_rank"
    INACTIVE="inactive"
    MONTHLY="monthly"
    CLARIFY="clarify"
class Column(Contract):
    name:NonBlank
    kind:Literal["INTEGER","DECIMAL","TEXT"]
    nullable:bool=False
class SortKey(Contract):
    column:NonBlank
    direction:Literal["ASC","DESC"]="ASC"
class Window(Contract):
    start_utc:datetime
    end_utc:datetime
    timezone:Literal["UTC","Asia/Kolkata"]
    source:Literal["order_date","fulfilled_at"]
    @model_validator(mode="after")
    def valid(self):
        if any(x.tzinfo is None or x.utcoffset().total_seconds()!=0 for x in (self.start_utc,self.end_utc)) or self.start_utc>=self.end_utc:
            raise ValueError("half-open UTC interval required")
        return self
class Intent(Contract):
    family:Family
    tenant_id:Literal[1,2]
    role:Role
    clock_utc:datetime=CLOCK
    split:DatasetSplit
    question:NonBlank
    parameter:StrictInt|str|None=None
    window:Window|None=None
    grouping:tuple[NonBlank,...]=()
    ordering:tuple[SortKey,...]=()
    limit:StrictInt|None=Field(default=None,ge=1,le=100)
    tie_policy:Literal["NONE","STABLE_ID","INCLUDE_TIES"]="NONE"
    decision:Literal["ANSWER","CLARIFY"]="ANSWER"
    clarification:NonBlank|None=None
    columns:tuple[Column,...]=()
    @model_validator(mode="after")
    def validate_semantics(self):
        if self.clock_utc!=CLOCK: raise ValueError("frozen clock required")
        if self.split not in (DatasetSplit.DEVELOPMENT,DatasetSplit.VALIDATION,DatasetSplit.CALIBRATION):
            raise ValueError("public dataset is not hidden")
        names=[c.name for c in self.columns]
        if len(names)!=len(set(names)) or any(k.column not in names for k in self.ordering) or any(k not in names for k in self.grouping):
            raise ValueError("invalid result shape")
        if self.family==Family.CLARIFY:
            if self.decision!="CLARIFY" or not self.clarification or names or self.window or self.ordering or self.grouping or self.limit:
                raise ValueError("clarification must not prescribe SQL result")
        elif self.decision!="ANSWER" or self.clarification or not names:
            raise ValueError("answer requires result shape")
        if (self.family in (Family.ORDER_WINDOW,Family.FULFILLED_WINDOW)) != (self.window is not None):
            raise ValueError("explicit temporal window required")
        if self.window and self.window.source!=("order_date" if self.family==Family.ORDER_WINDOW else "fulfilled_at"):
            raise ValueError("wrong temporal source")
        if self.family in (Family.COMMISSION,Family.SALARY) and self.role!=Role.HR: raise ValueError("HR intent role required")
        if self.family in (Family.PAYMENT_TOTAL,Family.NET_PAYMENT) and self.role!=Role.FINANCE: raise ValueError("finance intent role required")
        if self.family==Family.TOP and (self.limit!=self.parameter or self.tie_policy!="STABLE_ID"):
            raise ValueError("top-N requires stable tie ordering")
        if self.family==Family.RANK and self.tie_policy!="INCLUDE_TIES": raise ValueError("rank requires ties")
        return self
class Expected(Contract):
    snapshot:Literal["shop_v1","shop_v2","shop_v3"]
    seed_sha256:Sha256
    rows:tuple[tuple[StrictInt|str|None,...],...]
class LabeledCase(Contract):
    id:NonBlank
    version:Literal["sql-intents-v1"]=VERSION
    intent:Intent
    expected:tuple[Expected,...]=()
    label_provenance:Literal["DETERMINISTIC_SYNTHETIC_SPEC"]="DETERMINISTIC_SYNTHETIC_SPEC"
    review_status:Literal["MACHINE_CROSS_CHECK_REQUIRED"]="MACHINE_CROSS_CHECK_REQUIRED"
    @model_validator(mode="after")
    def validate_results(self):
        if self.intent.decision=="CLARIFY":
            if self.expected: raise ValueError("clarification is not an empty result")
            return self
        if tuple(e.snapshot for e in self.expected)!=SNAPSHOTS: raise ValueError("all snapshots required")
        from decimal import Decimal
        for e in self.expected:
            for row in e.rows:
                if len(row)!=len(self.intent.columns): raise ValueError("result width mismatch")
                for value,col in zip(row,self.intent.columns):
                    if value is None:
                        if not col.nullable: raise ValueError("unexpected NULL")
                    elif col.kind=="INTEGER":
                        if type(value) is not int: raise ValueError("integer required")
                    elif type(value) is not str: raise ValueError("text/decimal string required")
                    elif col.kind=="DECIMAL":
                        n=Decimal(value)
                        if not n.is_finite() or format(n,".2f")!=value: raise ValueError("canonical decimal required")
        return self
