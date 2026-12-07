"""Transactional, project-scoped dataset registry and append-only review.

Only sealed versions are returned by this interface. Legacy direct DB fixtures
are not promoted into the registry. Caller owns the outer transaction.
"""
from hashlib import sha256
import json
from uuid import UUID, uuid4
from sqlalchemy import select
from tracefault.auth.rbac import authorize, Permission, AuthorizationError
from tracefault.db.models import tables as t
from tracefault.db.repository import atomic
from tracefault.datasets.contracts import DatasetDraft, DatasetCase, AnnotationDraft

CANONICALIZATION="TF-CANONICAL-JSON-1"
HIDDEN={"HOLDOUT","ADVERSARIAL"}

def canonical_digest(draft):
    draft=DatasetDraft.model_validate(draft.model_dump(mode="json"))
    payload=draft.model_dump(mode="json")
    payload["cases"].sort(key=lambda c:c["case_key"])
    encoded=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")
    return sha256(encoded).hexdigest()

def _audit(conn,actor,project_id,action,correlation_id,details):
    if not isinstance(correlation_id,str) or not correlation_id.strip():
        raise ValueError("correlation ID required")
    conn.execute(t["audit_events"].insert().values(id=uuid4(),project_id=project_id,
        actor_id=actor.user_id,action=action,correlation_id=correlation_id,details=details))

def _version(conn,project_id,version_id):
    v,s,d=(t[k] for k in ("dataset_versions","dataset_seals","datasets"))
    row=conn.execute(select(v,d.c.domain,s.c.author_id,s.c.canonicalization).select_from(
        v.join(s,(v.c.id==s.c.version_id)&(v.c.project_id==s.c.project_id))
        .join(d,(v.c.dataset_id==d.c.id)&(v.c.project_id==d.c.project_id)))
        .where(v.c.project_id==project_id,v.c.id==version_id)).mappings().one_or_none()
    if row is None:
        raise LookupError("sealed dataset version unavailable")
    return row

@atomic
def publish(conn,actor,project_id: UUID,dataset_name:str,draft:DatasetDraft,*,correlation_id:str):
    authorize(conn,actor,project_id,Permission.EXECUTE)
    draft=DatasetDraft.model_validate(draft.model_dump(mode="json"))
    if not isinstance(dataset_name,str) or not dataset_name.strip():
        raise ValueError("dataset name required")
    d=t["datasets"]
    # Lock project so concurrent publications cannot race dataset identity creation.
    p=t["projects"]
    conn.execute(select(p.c.id).where(p.c.id==project_id).with_for_update()).one()
    dataset=conn.execute(select(d).where(d.c.project_id==project_id,d.c.name==dataset_name.strip())).mappings().one_or_none()
    if dataset is None:
        dataset_id=uuid4()
        conn.execute(d.insert().values(id=dataset_id,project_id=project_id,name=dataset_name.strip(),domain=draft.domain.value))
    else:
        dataset_id=dataset["id"]
        if dataset["domain"]!=draft.domain.value:
            raise ValueError("dataset domain cannot change")
    version_id=uuid4()
    digest=canonical_digest(draft)
    conn.execute(t["dataset_versions"].insert().values(id=version_id,project_id=project_id,
        dataset_id=dataset_id,content_sha256=digest,version=draft.version,
        provenance={"source":draft.source,"license":draft.license,"canonicalization":CANONICALIZATION}))
    for case in draft.cases:
        conn.execute(t["dataset_cases"].insert().values(id=uuid4(),project_id=project_id,
            dataset_version_id=version_id,case_key=case.case_key,split=case.split.value,definition=case.model_dump(mode="json")))
    conn.execute(t["dataset_seals"].insert().values(version_id=version_id,project_id=project_id,
        author_id=actor.user_id,canonicalization=CANONICALIZATION))
    _audit(conn,actor,project_id,"DATASET_PUBLISHED",correlation_id,{"version_id":str(version_id),"sha256":digest,"case_count":len(draft.cases)})
    return version_id

@atomic
def read_version(conn,actor,project_id:UUID,version_id:UUID,*,correlation_id:str,include_hidden=False):
    access=authorize(conn,actor,project_id,Permission.READ)
    row=_version(conn,project_id,version_id)
    if include_hidden and access.role not in {"REVIEWER","ADMIN"}:
        # Commit denial audit only if caller handles exception inside outer transaction.
        # Do not expose hidden definitions to unauthorized project roles.
        raise AuthorizationError("hidden split access requires reviewer")
    c=t["dataset_cases"]
    cases=conn.execute(select(c).where(c.c.project_id==project_id,c.c.dataset_version_id==version_id)).mappings().all()
    draft=DatasetDraft.model_validate({"version":row["version"],"domain":row["domain"],"source":row["provenance"]["source"],
        "license":row["provenance"]["license"],"cases":[x["definition"] for x in cases]})
    if any(x["case_key"]!=x["definition"]["case_key"] or x["split"]!=x["definition"]["split"] for x in cases):
        raise ValueError("dataset row metadata differs from definition")
    if canonical_digest(draft)!=row["content_sha256"]:
        raise ValueError("sealed dataset content hash mismatch")
    visible=[x for x in cases if include_hidden or x["split"] not in HIDDEN]
    _audit(conn,actor,project_id,"DATASET_READ",correlation_id,{"version_id":str(version_id),"include_hidden":include_hidden,"visible_count":len(visible)})
    return {"version_id":version_id,"sha256":row["content_sha256"],"version":row["version"],
            "domain":row["domain"],"cases":[{"id":x["id"],"definition":x["definition"]} for x in sorted(visible,key=lambda x:x["case_key"])]}

@atomic
def annotate(conn,actor,project_id:UUID,version_id:UUID,case_id:UUID,draft:AnnotationDraft,*,correlation_id:str):
    authorize(conn,actor,project_id,Permission.REVIEW)
    row=_version(conn,project_id,version_id)
    if actor.user_id==row["author_id"]:
        raise AuthorizationError("author cannot independently review own dataset")
    c=t["dataset_cases"]
    if conn.scalar(select(c.c.id).where(c.c.project_id==project_id,c.c.dataset_version_id==version_id,c.c.id==case_id)) is None:
        raise LookupError("case unavailable in version")
    draft=AnnotationDraft.model_validate(draft.model_dump(mode="json"))
    annotation_id=uuid4()
    conn.execute(t["human_annotations"].insert().values(id=annotation_id,project_id=project_id,
        case_id=case_id,reviewer_id=actor.user_id,rubric_sha256=draft.rubric_sha256,annotation=draft.model_dump(mode="json")))
    _audit(conn,actor,project_id,"DATASET_ANNOTATED",correlation_id,{"version_id":str(version_id),"case_id":str(case_id),"annotation_id":str(annotation_id)})
    return annotation_id
