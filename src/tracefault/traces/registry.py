"""Persist and read sanitized case traces with real artifact links."""
from uuid import uuid4
from sqlalchemy import select
from tracefault.auth.rbac import authorize,Permission,AuthorizationError
from tracefault.db.models import tables as t
from tracefault.db.repository import atomic
from tracefault.datasets.registry import _audit,HIDDEN
from tracefault.traces.redaction import sanitize,Stage,Gap

def _case(conn,actor,project,case_id,permission,lock=False):
    access=authorize(conn,actor,project,permission)
    c,r,d=(t[k] for k in ("case_executions","runs","dataset_cases"))
    stmt=select(c.c.run_id,c.c.case_id,r.c.status,d.c.split).select_from(c).join(r,
        (c.c.run_id==r.c.id)&(c.c.project_id==r.c.project_id)).join(d,
        (c.c.case_id==d.c.id)&(c.c.project_id==d.c.project_id)).where(c.c.project_id==project,c.c.id==case_id)
    if lock: stmt=stmt.with_for_update(of=r)
    row=conn.execute(stmt).mappings().one_or_none()
    if row is None: raise LookupError("case unavailable")
    if row["split"] in HIDDEN and access.role not in {"ADMIN","REVIEWER"}:
        raise AuthorizationError("hidden trace requires reviewer access")
    return row

@atomic
def persist(conn,actor,project,case_id,capture,store):
    row=_case(conn,actor,project,case_id,Permission.EXECUTE,True)
    if row["status"]!="PERSISTING" or capture.project_id!=project or capture.run_id!=row["run_id"] or capture.dataset_case_id!=row["case_id"]:
        raise ValueError("trace scope or stage mismatch")
    records=capture.records()
    ids={}
    roots=0
    for s in records:
        safe,gaps=sanitize(s.attributes)
        if gaps or safe!=s.attributes: raise ValueError("unsafe trace attributes")
        if s.parent_id is None: roots+=1
        elif s.parent_id not in ids: raise ValueError("missing trace parent")
        if s.span_id in ids or s.trace_id!=records[0].trace_id: raise ValueError("inconsistent trace identity")
        ident=uuid4()
        ids[s.span_id]=ident
        conn.execute(t["trace_spans"].insert().values(id=ident,project_id=project,case_execution_id=case_id,
            parent_span_id=ids.get(s.parent_id),stage=Stage(s.stage).value,attributes=safe))
        conn.execute(t["trace_identity"].insert().values(span_id=ident,project_id=project,case_execution_id=case_id,
            correlation_id=capture.correlation_id,otel_trace_id=s.trace_id,otel_span_id=s.span_id,
            start_ns=s.start_ns,end_ns=s.end_ns,status=s.status,missing_evidence=[Gap(g).value for g in s.missing_evidence]))
        for eid in s.evidence_ids:
            a=t["artifact_index"]
            evidence=conn.execute(select(a).where(a.c.project_id==project,a.c.case_execution_id==case_id,a.c.evidence_id==eid)).mappings().one_or_none()
            if evidence is None: raise ValueError("linked evidence is unavailable in case")
            store.read(project,evidence["content_sha256"],evidence["size_bytes"])
            conn.execute(t["trace_evidence_links"].insert().values(span_id=ident,evidence_id=eid,project_id=project,case_execution_id=case_id))
    if roots!=1 or records[0].stage!=Stage.CASE: raise ValueError("invalid trace root")
    _audit(conn,actor,project,"TRACE_PERSISTED",str(capture.correlation_id),{"case_execution_id":str(case_id),"span_count":len(ids)})
    return tuple(ids.values())

@atomic
def read(conn,actor,project,case_id,correlation_id):
    _case(conn,actor,project,case_id,Permission.READ)
    s,i,l=(t[k] for k in ("trace_spans","trace_identity","trace_evidence_links"))
    rows=conn.execute(select(s,i).select_from(s).join(i,i.c.span_id==s.c.id).where(s.c.project_id==project,s.c.case_execution_id==case_id,
        i.c.correlation_id==correlation_id).order_by(i.c.start_ns,i.c.span_id)).mappings().all()
    results=[]
    for row in rows:
        safe,gaps=sanitize(row["attributes"])
        if gaps or safe!=row["attributes"]: raise ValueError("stored trace policy mismatch")
        links=conn.execute(select(l.c.evidence_id).where(l.c.project_id==project,l.c.span_id==row["id"])).scalars().all()
        results.append({"id":str(row["id"]),"parent_span_id":str(row["parent_span_id"]) if row["parent_span_id"] else None,
            "stage":Stage(row["stage"]).value,"trace_id":row["otel_trace_id"],"span_id":row["otel_span_id"],"correlation_id":str(correlation_id),
            "start_ns":row["start_ns"],"end_ns":row["end_ns"],"status":row["status"],"attributes":safe,
            "missing_evidence":[Gap(g).value for g in row["missing_evidence"]],"evidence_ids":sorted(map(str,links))})
    if not results: raise LookupError("trace unavailable")
    _audit(conn,actor,project,"TRACE_READ",str(correlation_id),{"case_execution_id":str(case_id),"span_count":len(results)})
    return results
