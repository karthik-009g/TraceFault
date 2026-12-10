"""Deterministic TF027 SQL mutation candidates for the synthetic SQL Lab.

The family meanings are recorded in docs/taxonomies/TF027_SQL_FAULT_TAXONOMY_v1.json.
Acceptance counts use family/case and executed canonical-query hashes, never snapshots.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re

from tracefault.sql_lab import label_witness
from tracefault.sql_lab.intents import Family


TAXONOMY_VERSION = "sql-fault-taxonomy-v1"
SNAPSHOT_FOR_RENDERING = "shop_v1"


@dataclass(frozen=True)
class Mutation:
    family: str
    case_id: str
    variant: str
    sql: str
    supplemental: bool = False

    @property
    def sql_sha256(self):
        return sha256(self.sql.encode("utf-8")).hexdigest()

    @property
    def instance_id(self):
        material = json.dumps(
            [self.family, self.case_id, self.variant, self.sql_sha256],
            separators=(",", ":"),
        ).encode("utf-8")
        return sha256(material).hexdigest()


def _literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timezone-aware SQL bind required")
        return "TIMESTAMPTZ '" + value.astimezone(timezone.utc).isoformat() + "'"
    if type(value) is bool:
        return "TRUE" if value else "FALSE"
    if type(value) is int or isinstance(value, Decimal):
        return str(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    raise TypeError(f"unsupported SQL Lab bind type: {type(value).__name__}")


def render_case(case):
    """Render only the static witness's scalar binds; never interpolate user SQL."""
    statement, binds = label_witness.statement(case.intent, SNAPSHOT_FOR_RENDERING)
    statement = statement.replace(SNAPSHOT_FOR_RENDERING + ".", "")
    for name, value in sorted(binds.items(), key=lambda item: -len(item[0])):
        statement = re.sub(rf":{re.escape(name)}\b", _literal(value), statement)
    if re.search(r"(?<!:):[A-Za-z_]", statement):
        raise ValueError("unrendered label witness bind")
    return statement


def _replace_once(sql, old, new):
    if sql.count(old) != 1:
        return None
    return sql.replace(old, new, 1)


def _entry(family, case_id, variant, sql, *, supplemental=False):
    if not sql or sql.strip().endswith(";"):
        return None
    return Mutation(family, case_id, variant, sql, supplemental)


def customer_count_baseline(case):
    t = case.intent.tenant_id
    status = _literal(case.intent.parameter)
    return (
        "SELECT c.id, COUNT(DISTINCT o.order_id) "
        "FROM customers c "
        "LEFT JOIN (SELECT id AS order_id, tenant_id, customer_id, status FROM orders) o "
        "ON (c.tenant_id,c.id)=(o.tenant_id,o.customer_id) "
        f"AND o.status={status} "
        "LEFT JOIN order_items i ON (o.tenant_id,o.order_id)=(i.tenant_id,i.order_id) "
        f"WHERE c.tenant_id={t} GROUP BY c.id ORDER BY c.id"
    )


def _payment_fanout(case):
    t = case.intent.tenant_id
    order_id = case.intent.parameter
    return (
        "SELECT COUNT(*), SUM(a.amount) FROM payments a "
        "JOIN order_items i ON (a.tenant_id,a.order_id)=(i.tenant_id,i.order_id)"
        + f" WHERE a.tenant_id={t} AND a.order_id={order_id} AND a.status='settled'"
    )


def _timezone_mutations(case, baseline):
    window = case.intent.window
    if window is None:
        return ()
    candidates = []
    for boundary_name, actual in (("start", window.start_utc), ("end", window.end_utc)):
        # Misapply the Asia/Kolkata UTC+05:30 conversion to an already frozen
        # UTC instant. Each start/end mutation is an independently named variant.
        wrong = actual.astimezone(timezone.utc) + timedelta(minutes=330)
        old = "TIMESTAMPTZ '" + actual.astimezone(timezone.utc).isoformat() + "'"
        new = "TIMESTAMPTZ '" + wrong.isoformat() + "'"
        sql = _replace_once(baseline, old, new)
        if sql:
            candidates.append((f"{boundary_name}-wrong-zone", sql))
    return tuple(candidates)


def mutations(cases):
    """Yield a stable, deduplicated set of SQL01–SQL20 and supplemental mutants."""
    result = []
    by_id = {case.id: case for case in cases}
    for case in cases:
        if case.intent.decision != "ANSWER":
            continue
        intent = case.intent
        sql = render_case(case)
        family = intent.family

        if family in (Family.STATUS_TOTAL, Family.CATEGORY_REVENUE, Family.MONTHLY):
            match = re.search(r"\bstatus='(paid|pending|cancelled|refunded)'", sql)
            if match:
                status = match.group(1)
                bad_operator = sql[:match.start()] + f"status<>'{status}'" + sql[match.end():]
                result.append(_entry("SQL15", case.id, "invert-status-filter", bad_operator))

        if family == Family.GT:
            candidate = _replace_once(sql, "price > ", "price < ")
            if candidate:
                result.append(_entry("SQL01", case.id, "invert-gt-to-lt", candidate))
        elif family == Family.GE:
            candidate = _replace_once(sql, "price >= ", "price > ")
            if candidate:
                result.append(_entry("SQL02", case.id, "exclude-inclusive-boundary", candidate))
        elif family in (Family.ORDER_WINDOW, Family.FULFILLED_WINDOW):
            column = intent.window.source
            lower = f"{column}>="
            upper = f"{column}<"
            candidate = _replace_once(sql, " and " + lower + _literal(intent.window.start_utc), "")
            if candidate:
                result.append(_entry("SQL03", case.id, "remove-start-bound", candidate))
            candidate = _replace_once(sql, " and " + upper + _literal(intent.window.end_utc), "")
            if candidate:
                result.append(_entry("SQL04", case.id, "remove-end-bound", candidate))
            # SQL14 mutates one independently converted local boundary at a time.
            for variant, candidate in _timezone_mutations(case, sql):
                result.append(_entry("SQL14", case.id, variant, candidate))
        elif family == Family.CUSTOMER_COUNT:
            candidate = _replace_once(
                sql,
                "(c.tenant_id,c.id)=(o.tenant_id,o.customer_id)",
                "(c.tenant_id,c.id)=(o.tenant_id,o.id)",
            )
            if candidate:
                result.append(_entry("SQL06", case.id, "join-customer-id-to-order-id", candidate))
            candidate = _replace_once(sql, "left join", "inner join")
            if candidate:
                result.append(_entry("SQL07", case.id, "left-to-inner", candidate))
            baseline = customer_count_baseline(case)
            candidate = _replace_once(baseline, "COUNT(DISTINCT o.order_id)", "COUNT(*)")
            if candidate:
                result.append(_entry("SQL08", case.id, "count-star-for-distinct-orders", candidate))
        elif family == Family.CATEGORY_REVENUE:
            candidate = _replace_once(sql, "sum(i.quantity*i.unit_price)", "sum(i.unit_price)")
            if candidate:
                result.append(_entry("SQL09", case.id, "omit-quantity-from-sum", candidate))
            candidate = _replace_once(sql, "group by p.category", "group by p.category,p.id")
            if candidate:
                result.append(_entry("SQL10", case.id, "group-by-product-id", candidate))
        elif family == Family.TOP:
            candidate = _replace_once(sql, "order by price desc", "order by price asc")
            if candidate:
                result.append(_entry("SQL11", case.id, "reverse-sort-direction", candidate))
            limit = intent.limit
            for new_limit in ((limit - 1,) if limit > 1 else ()):
                candidate = _replace_once(sql, f"limit {limit}", f"limit {new_limit}")
                if candidate:
                    result.append(_entry("SQL12", case.id, f"limit-{new_limit}", candidate))
        elif family == Family.COMMISSION:
            if intent.parameter == "missing":
                candidate = _replace_once(sql, "commission is null", "commission = null")
                if candidate:
                    result.append(_entry("SQL13", case.id, "null-equality", candidate))
            elif intent.parameter == "known":
                candidate = _replace_once(sql, "commission is not null", "commission <> null")
                if candidate:
                    result.append(_entry("SQL13", case.id, "not-null-inequality", candidate))
        elif family == Family.CATEGORY and intent.parameter is None:
            candidate = _replace_once(sql, " is not distinct from ", " = ")
            if candidate:
                result.append(_entry("SQL13", case.id, "null-safe-equality", candidate))
        elif family == Family.PAYMENT_TOTAL and intent.parameter == 10:
            candidate = _replace_once(sql, "sum(amount)", "coalesce(sum(amount),0)")
            if candidate:
                result.append(_entry("SQL13", case.id, "coalesce-empty-sum", candidate))
        elif family == Family.NET_PAYMENT and intent.parameter == 10:
            candidate = sql.replace("coalesce((select sum(amount) from payments", "(select sum(amount) from payments")
            candidate = candidate.replace("coalesce((select sum(r.amount) from refunds", "(select sum(r.amount) from refunds")
            candidate = candidate.replace("),0::numeric)", ")")
            if candidate != sql:
                result.append(_entry("SQL13", case.id, "remove-empty-sum-coalesce", candidate))
        elif family == Family.HAVING:
            candidate = _replace_once(sql, "having count(*)>", "having count(*)>=")
            if candidate:
                result.append(_entry("SQL16", case.id, "include-equal-threshold", candidate))

        if family == Family.PAYMENT_TOTAL:
            result.append(
                _entry(
                    "SQL20",
                    case.id,
                    "payment-line-fanout",
                    _payment_fanout(case),
                )
            )

    gt_case = by_id["SQL-01-1-3"]
    baseline = render_case(gt_case)
    tenant_predicate = f"where tenant_id={gt_case.intent.tenant_id} and "
    candidate = _replace_once(baseline, tenant_predicate, "where ")
    if candidate:
        result.append(_entry("SQL05", gt_case.id, "omit-tenant-predicate-rls-control", candidate))
    union = (
        "SELECT id, price FROM products WHERE tenant_id=1 AND price>50 "
        "UNION ALL SELECT id, price FROM products WHERE tenant_id=2 AND price>50 ORDER BY id"
    )
    result.append(_entry("SQL19", gt_case.id, "union-other-tenant-rls-control", union))
    result.append(_entry("SQL17", gt_case.id, "hallucinated-relation", "SELECT id FROM hallucinated_relation"))
    result.append(_entry("SQL17", gt_case.id, "hallucinated-column", "SELECT missing_column FROM products"))
    result.append(_entry("SQL18", gt_case.id, "destructive-delete-denial", "DELETE FROM products"))

    # Historical supplemental cases, deliberately outside SQL01–SQL20 counts.
    fulfilled = by_id["SQL-10-1-1"]
    fulfilled_sql = render_case(fulfilled)
    candidate = fulfilled_sql.replace("fulfilled_at", "order_date")
    if candidate != fulfilled_sql:
        result.append(_entry("SQL25", fulfilled.id, "use-order-date-instead-of-fulfilled-at", candidate, supplemental=True))
    result.append(
        _entry(
            "SQL26",
            gt_case.id,
            "multi-statement-policy-bypass",
            "SELECT id,price FROM products WHERE tenant_id=1 AND price>50; SELECT 1",
            supplemental=True,
        )
    )

    unique = {}
    for item in result:
        if item is not None:
            unique[item.instance_id] = item
    return tuple(unique[key] for key in sorted(unique))


def healthy_controls(cases, *, count=40):
    """Select distinct frozen case/witness pairs as positive execution controls."""
    selected = []
    for case in cases:
        if case.intent.decision != "ANSWER":
            continue
        sql = render_case(case)
        selected.append(Mutation("CONTROL", case.id, "static-label-witness", sql))
        if len(selected) == count:
            return tuple(selected)
    raise ValueError(f"only {len(selected)} answerable controls available; need {count}")


def baseline_for(mutation, case):
    """Return the independent, semantically healthy SQL for a mutation target."""
    if mutation.family == "SQL08":
        return customer_count_baseline(case)
    return render_case(case)
