"""Resolve recorded evidence only through existing scoped CAS metadata."""
from uuid import UUID
from sqlalchemy import select
from tracefault.db.models import tables as t
from tracefault.artifacts.registry import read
from tracefault.sut.contracts import AdapterFailure

class RecordedSource:
    def __init__(self,engine,actor,store,evidence_id):
        self.engine,self.actor,self.store,self.evidence_id=engine,actor,store,evidence_id
    def load(self,manifest,request):
        project=UUID(manifest.project_id)
        r,c,e,a,d=(t[k] for k in ("runs","case_executions","evidence_objects","artifact_index","dataset_cases"))
        try:
            with self.engine.begin() as conn:
                row=conn.execute(select(a.c.content_sha256,r.c.manifest,c.c.execution_status,e.c.media_type,d.c.case_key,d.c.definition)
                    .select_from(a).join(e,a.c.evidence_id==e.c.id)
                    .join(c,e.c.case_execution_id==c.c.id).join(r,c.c.run_id==r.c.id).join(d,c.c.case_id==d.c.id)
                    .where(a.c.project_id==project,r.c.project_id==project,c.c.project_id==project,e.c.project_id==project,
                        a.c.evidence_id==self.evidence_id,r.c.id==manifest.source_run_id,
                        r.c.status.in_(["COMPLETED","PARTIAL"]),c.c.case_id==request.dataset_case_id,
                        r.c.dataset_version_id==UUID(manifest.dataset.id))).mappings().one_or_none()
                if (row is None or row["execution_status"]!="COMPLETED" or row["media_type"]!="application/json"
                    or row["case_key"]!=request.case_key or row["definition"]["prompt"]!=request.prompt or request.parameters):
                    raise ValueError()
                source=row["manifest"]
                if source["sut"]!=manifest.sut.model_dump(mode="json") or source["dataset"]!=manifest.dataset.model_dump(mode="json"):
                    raise ValueError()
                data=read(conn,self.actor,project,self.evidence_id,self.store,correlation_id=str(manifest.run_id))
                return data,self.evidence_id,row["content_sha256"]
        except Exception as exc:
            raise AdapterFailure("HARNESS_FAILURE","REPLAY_UNAVAILABLE") from exc
