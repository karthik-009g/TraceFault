"""Scoped artifact attachment, verified reads, signed access and canonical JSONL indexes."""
import hashlib,hmac,json,time
from functools import wraps
from uuid import UUID
from sqlalchemy import select
from tracefault.auth.rbac import authorize,Permission,AuthorizationError
from tracefault.db.models import tables as t
from tracefault.db.repository import atomic
from tracefault.datasets.registry import _audit,HIDDEN
from tracefault.artifacts.store import ArtifactError

def _canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")

def _evidence(conn,actor,project,evidence,permission):
    access=authorize(conn,actor,project,permission)
    e,c,r,d=(t[k] for k in ("evidence_objects","case_executions","runs","dataset_cases"))
    row=conn.execute(select(e,r.c.id.label("run_id"),r.c.status.label("run_status"),d.c.split).select_from(e)
        .join(c,(e.c.case_execution_id==c.c.id)&(e.c.project_id==c.c.project_id))
        .join(r,(c.c.run_id==r.c.id)&(c.c.project_id==r.c.project_id))
        .join(d,(c.c.case_id==d.c.id)&(c.c.project_id==d.c.project_id))
        .where(e.c.project_id==project,e.c.id==evidence)).mappings().one_or_none()
    if row is None: raise LookupError("evidence unavailable in project")
    if row["split"] in HIDDEN and access.role not in {"ADMIN","REVIEWER"}:
        raise AuthorizationError("hidden evidence requires reviewer access")
    return row

def _index(conn,project,evidence):
    a=t["artifact_index"]
    return conn.execute(select(a).where(a.c.project_id==project,a.c.evidence_id==evidence)).mappings().one_or_none()

@atomic
def attach(conn,actor,project,evidence,store,size,chunks,*,correlation_id):
    row=_evidence(conn,actor,project,evidence,Permission.EXECUTE)
    if row["run_status"]!="PERSISTING": raise ArtifactError("attachment requires persistence stage")
    digest=row["content_sha256"]
    # Validate incoming bytes even on replay; never bless an incomplete upload.
    store.put(project,digest,size,chunks)
    existing=_index(conn,project,evidence)
    if existing:
        if existing["size_bytes"]!=size or existing["content_sha256"]!=digest: raise ArtifactError("conflicting artifact identity")
        return digest
    from sqlalchemy.dialects.postgresql import insert
    a=t["artifact_index"]
    conn.execute(insert(a).values(evidence_id=evidence,project_id=project,case_execution_id=row["case_execution_id"],
        content_sha256=digest,size_bytes=size).on_conflict_do_nothing(index_elements=[a.c.evidence_id]))
    confirmed=_index(conn,project,evidence)
    if confirmed is None or confirmed["size_bytes"]!=size or confirmed["content_sha256"]!=digest:
        raise ArtifactError("artifact index conflict")
    _audit(conn,actor,project,"ARTIFACT_ATTACHED",correlation_id,{"evidence_id":str(evidence),"sha256":digest,"size_bytes":size})
    return digest

@atomic
def read(conn,actor,project,evidence,store,*,correlation_id):
    row=_evidence(conn,actor,project,evidence,Permission.READ)
    index=_index(conn,project,evidence)
    if index is None or index["content_sha256"]!=row["content_sha256"]:
        raise ArtifactError("artifact missing or inconsistent")
    data=store.read(project,index["content_sha256"],index["size_bytes"])
    _audit(conn,actor,project,"ARTIFACT_READ",correlation_id,{"evidence_id":str(evidence),"sha256":index["content_sha256"]})
    return data

def _atomic_method(fn):
    @wraps(fn)
    def wrapped(self,conn,*args,**kwargs):
        return atomic(lambda db: fn(self,db,*args,**kwargs))(conn)
    return wrapped

class SignedAccess:
    """Short-lived, subject-bound HMAC ticket, not a public bucket URL."""
    def __init__(self,key):
        if type(key) is not bytes or len(key)<32: raise ValueError("at least 32 secret bytes required")
        self.key=key
    def _sign(self,payload):
        return hmac.new(self.key,payload,hashlib.sha256).hexdigest()
    @_atomic_method
    def issue(self,conn,actor,project,evidence,*,ttl=60,correlation_id):
        if type(ttl) is not int or not 1<=ttl<=300: raise ValueError("invalid ticket lifetime")
        _evidence(conn,actor,project,evidence,Permission.READ)
        index=_index(conn,project,evidence)
        if index is None: raise ArtifactError("artifact not registered")
        payload=_canonical({"v":1,"purpose":"read","actor":str(actor.user_id),"project":str(project),
            "evidence":str(evidence),"sha256":index["content_sha256"],"expires":int(time.time())+ttl})
        _audit(conn,actor,project,"ARTIFACT_TICKET_ISSUED",correlation_id,{"evidence_id":str(evidence)})
        return payload.hex()+"."+self._sign(payload)
    @_atomic_method
    def redeem(self,conn,actor,project,evidence,ticket,store,*,correlation_id):
        try:
            if type(ticket) is not str or len(ticket)>4096: raise ValueError()
            body,mac=ticket.split(".")
            payload=bytes.fromhex(body)
            if not hmac.compare_digest(self._sign(payload),mac): raise ValueError()
            data=json.loads(payload)
            if (set(data)!={"v","purpose","actor","project","evidence","sha256","expires"} or
                data["v"]!=1 or data["purpose"]!="read" or data["actor"]!=str(actor.user_id) or
                data["project"]!=str(project) or data["evidence"]!=str(evidence) or
                type(data["expires"]) is not int or data["expires"]<=int(time.time())): raise ValueError()
        except (ValueError,TypeError,KeyError,UnicodeError) as exc:
            raise AuthorizationError("invalid or expired artifact ticket") from exc
        _evidence(conn,actor,project,evidence,Permission.READ)
        index=_index(conn,project,evidence)
        if index is None or index["content_sha256"]!=data["sha256"]: raise AuthorizationError("ticket artifact unavailable")
        return read(conn,actor,project,evidence,store,correlation_id=correlation_id)

@atomic
def export_index(conn,actor,project,run_id,store,*,correlation_id):
    access=authorize(conn,actor,project,Permission.READ)
    r,e,c,a=(t[k] for k in ("runs","evidence_objects","case_executions","artifact_index"))
    run=conn.execute(select(r).where(r.c.project_id==project,r.c.id==run_id)).mappings().one_or_none()
    if run is None: raise LookupError("run unavailable")
    if run["status"] not in {"COMPLETED","PARTIAL","FAILED_INFRA","CANCELLED"}: raise ArtifactError("run not terminal")
    if run["manifest"]["dataset"]["split"] in HIDDEN and access.role not in {"ADMIN","REVIEWER"}:
        raise AuthorizationError("hidden index requires reviewer access")
    rows=conn.execute(select(e,a.c.content_sha256.label("indexed_sha"),a.c.size_bytes).select_from(e)
        .join(c,(e.c.case_execution_id==c.c.id)&(e.c.project_id==c.c.project_id))
        .outerjoin(a,(a.c.evidence_id==e.c.id)&(a.c.project_id==e.c.project_id))
        .where(c.c.run_id==run_id,c.c.project_id==project).order_by(e.c.id).limit(1001)).mappings().all()
    if len(rows)>1000: raise ArtifactError("export exceeds bounded index size")
    records=[]
    for row in rows:
        if row["indexed_sha"]!=row["content_sha256"] or row["size_bytes"] is None:
            raise ArtifactError("incomplete evidence index")
        store.read(project,row["content_sha256"],row["size_bytes"])
        records.append({"evidence_id":str(row["id"]),"case_execution_id":str(row["case_execution_id"]),
            "sha256":row["content_sha256"],"size_bytes":row["size_bytes"],"media_type":row["media_type"],"grade":row["grade"]})
    header={"schema":"TF-ARTIFACT-INDEX-1","project_id":str(project),"run_id":str(run_id),"count":len(records)}
    jsonl=b"".join(_canonical(item)+b"\n" for item in [header,*records])
    digest=hashlib.sha256(jsonl).hexdigest()
    _audit(conn,actor,project,"ARTIFACT_INDEX_EXPORTED",correlation_id,{"run_id":str(run_id),"sha256":digest,"count":len(records)})
    return jsonl,digest
