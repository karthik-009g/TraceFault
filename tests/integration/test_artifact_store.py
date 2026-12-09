"""TF015: real filesystem and PostgreSQL artifact integrity tests."""
import hashlib,json,os,tempfile,unittest
from pathlib import Path
from uuid import uuid4,UUID
from unittest.mock import patch
from sqlalchemy import select,text
from sqlalchemy.exc import IntegrityError
from tracefault.auth.rbac import AuthorizationError
from tracefault.db.migrate import migrate
from tracefault.db.session import make_engine
from tracefault.db.models import tables as t
from tracefault.execution.lifecycle import record_case
from tracefault.artifacts.store import FileStore,ArtifactError,MAX_BYTES
from tracefault.artifacts import registry as ar
import test_run_lifecycle as fixtures

DATA=b'{"value":1}'
H=hashlib.sha256(DATA).hexdigest()
class FilesystemTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=FileStore(self.tmp.name);self.p=uuid4()
    def test_atomic_deduplication(self):
        self.store.put(self.p,H,len(DATA),[DATA[:3],DATA[3:]])
        path=Path(self.tmp.name)/self.p.hex/H
        inode=path.stat().st_ino
        self.store.put(self.p,H,len(DATA),[DATA])
        self.assertEqual(inode,path.stat().st_ino)
        self.assertEqual(self.store.read(self.p,H,len(DATA)),DATA)
        self.assertEqual(path.stat().st_mode&0o777,0o400)
    def test_interrupted_upload_no_published_blob(self):
        def broken():
            yield DATA[:3]
            raise IOError("controlled interruption")
        with self.assertRaises(IOError): self.store.put(self.p,H,len(DATA),broken())
        self.assertEqual(list((Path(self.tmp.name)/self.p.hex).iterdir()),[])
    def test_size_hash_and_path_rejected(self):
        for digest,size,chunks in [(H,len(DATA),[DATA[:-1]]),(H,len(DATA),[DATA+b"x"]),(H,len(DATA),[b"x"*len(DATA)]),("../escape",len(DATA),[DATA]),(H,MAX_BYTES+1,[])]:
            with self.subTest(digest=digest,size=size),self.assertRaises(ArtifactError):
                self.store.put(self.p,digest,size,chunks)
        self.assertEqual(list((Path(self.tmp.name)/self.p.hex).iterdir()),[])
    def test_corruption_detected_never_overwritten(self):
        self.store.put(self.p,H,len(DATA),[DATA])
        path=Path(self.tmp.name)/self.p.hex/H
        path.chmod(0o600);path.write_bytes(b"x"*len(DATA));path.chmod(0o400)
        with self.assertRaises(ArtifactError): self.store.read(self.p,H,len(DATA))
        with self.assertRaises(ArtifactError): self.store.put(self.p,H,len(DATA),[DATA])
        self.assertEqual(path.read_bytes(),b"x"*len(DATA))
    def test_symlink_not_followed(self):
        target=Path(self.tmp.name)/"outside";target.write_bytes(DATA);target.chmod(0o400)
        path=self.store._path(self.p,H);path.symlink_to(target)
        with self.assertRaises(ArtifactError): self.store.read(self.p,H,len(DATA))
        with self.assertRaises(ArtifactError): self.store.put(self.p,H,len(DATA),[DATA])
    def test_project_namespace_isolated(self):
        self.store.put(self.p,H,len(DATA),[DATA])
        with self.assertRaises(ArtifactError): self.store.read(uuid4(),H,len(DATA))
    def test_concurrent_identical_uploads(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:self.store.put(self.p,H,len(DATA),[DATA]),range(4)))
        self.assertEqual(results,[H]*4)
        self.assertEqual(len(list((Path(self.tmp.name)/self.p.hex).iterdir())),1)

class IndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ["TRACEFAULT_TEST_DATABASE_URL"];cls.engine=make_engine(cls.url)
        with cls.engine.connect() as c:
            if c.scalar(text("select current_database()"))!="tracefault_test" or c.scalar(text("select version_num from alembic_version"))!="0006":
                raise RuntimeError("dedicated revision 0006 required")
            print("artifact_postgres_server="+c.scalar(text("select version()")),flush=True)
        migrate(cls.url,"0007")
    @classmethod
    def tearDownClass(cls): cls.engine.dispose()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=FileStore(self.tmp.name);self.signer=ar.SignedAccess(os.urandom(32))
        self.f=fixtures.LifecycleTests("test_idempotent_schedule_and_conflicting_payload")
        self.f.engine=self.engine;self.f.setUp()
        record=self.f.case("a");payload=record.model_dump(mode="json")
        payload["evidence"][0]["sha256"]=H
        from tracefault.core.contracts import CaseRecord
        record=CaseRecord.model_validate(payload);self.eid=record.evidence[0].evidence_id
        with self.engine.begin() as c:
            self.f.persist_stage(c)
            self.ce=record_case(c,self.f.actor,self.f.p,record,correlation_id="record")
    def attach(self,c):
        return ar.attach(c,self.f.actor,self.f.p,self.eid,self.store,len(DATA),[DATA],correlation_id="attach")
    def read(self,c,actor=None):
        return ar.read(c,actor or self.f.viewer,self.f.p,self.eid,self.store,correlation_id="read")
    def test_attach_read_and_replay(self):
        with self.engine.begin() as c:
            self.assertEqual(self.attach(c),H);self.assertEqual(self.attach(c),H)
            self.assertEqual(self.read(c),DATA)
    def test_incomplete_upload_never_indexed(self):
        with self.engine.begin() as c:
            with self.assertRaises(ArtifactError):
                ar.attach(c,self.f.actor,self.f.p,self.eid,self.store,len(DATA),[DATA[:-1]],correlation_id="bad")
            self.assertIsNone(ar._index(c,self.f.p,self.eid))
            with self.assertRaises(ArtifactError): self.read(c)
    def test_index_immutability_and_evidence_guard(self):
        with self.engine.begin() as c:
            self.attach(c);a=t["artifact_index"];e=t["evidence_objects"]
            for stmt in (a.update().where(a.c.evidence_id==self.eid).values(size_bytes=1),a.delete().where(a.c.evidence_id==self.eid),
                e.update().where(e.c.id==self.eid).values(content_sha256="b"*64)):
                with self.assertRaises(IntegrityError):
                    with c.begin_nested(): c.execute(stmt)
    def test_index_cannot_reference_wrong_digest(self):
        with self.engine.begin() as c:
            with self.assertRaises(IntegrityError):
                with c.begin_nested(): c.execute(t["artifact_index"].insert().values(project_id=self.f.p,evidence_id=self.eid,case_execution_id=self.ce,content_sha256="b"*64,size_bytes=1))
    def test_cross_project_and_viewer_write_denial(self):
        other=fixtures.LifecycleTests("test_idempotent_schedule_and_conflicting_payload")
        other.engine=self.engine;other.setUp()
        with self.engine.begin() as c:
            self.attach(c)
            with self.assertRaises(AuthorizationError): ar.read(c,other.actor,self.f.p,self.eid,self.store,correlation_id="cross")
            with self.assertRaises(LookupError): ar.read(c,other.actor,other.p,self.eid,self.store,correlation_id="cross")
            with self.assertRaises(AuthorizationError): ar.attach(c,self.f.viewer,self.f.p,self.eid,self.store,len(DATA),[DATA],correlation_id="denied")
    def test_signed_ticket_tamper_subject_scope_expiry_and_revocation(self):
        f=self.f
        with self.engine.begin() as c:
            self.attach(c)
            with patch("tracefault.artifacts.registry.time.time",return_value=100):
                ticket=self.signer.issue(c,f.viewer,f.p,self.eid,ttl=60,correlation_id="issue")
                def redeem(actor=f.viewer,project=f.p,eid=self.eid,token=ticket):
                    return self.signer.redeem(c,actor,project,eid,token,self.store,correlation_id="redeem")
                self.assertEqual(redeem(),DATA)
                for changes in ({"actor":f.actor},{"project":uuid4()},{"eid":uuid4()},{"token":ticket[:-1]+("0" if ticket[-1]!="0" else "1")}):
                    with self.assertRaises(AuthorizationError): redeem(**changes)
                with patch("tracefault.artifacts.registry.time.time",return_value=160):
                    with self.assertRaises(AuthorizationError): redeem()
                c.execute(t["users"].update().where(t["users"].c.id==f.viewer.user_id).values(active=False))
                with self.assertRaises(AuthorizationError): redeem()
    def test_export_jsonl_deterministic_and_corruption_fails(self):
        with self.engine.begin() as c:
            self.attach(c)
            with self.assertRaises(ArtifactError): ar.export_index(c,self.f.viewer,self.f.p,self.f.m.run_id,self.store,correlation_id="early")
            self.f.finish(c)
            def export(): return ar.export_index(c,self.f.viewer,self.f.p,self.f.m.run_id,self.store,correlation_id="export")
            data,digest=export()
            self.assertEqual((data,digest),export())
            self.assertEqual(hashlib.sha256(data).hexdigest(),digest)
            header,row=map(json.loads,data.splitlines())
            self.assertEqual(header["count"],1);self.assertEqual(row["sha256"],H)
            with self.assertRaises(ArtifactError): self.attach(c)
            path=self.store._path(self.f.p,H);path.unlink()
            with self.assertRaises(ArtifactError): export()
    def test_export_missing_artifact_fails_closed(self):
        with self.engine.begin() as c:
            self.f.finish(c)
            with self.assertRaises(ArtifactError): ar.export_index(c,self.f.viewer,self.f.p,self.f.m.run_id,self.store,correlation_id="missing")
    def test_failed_audit_rolls_back_index(self):
        with self.engine.begin() as c:
            with self.assertRaises(ValueError): ar.attach(c,self.f.actor,self.f.p,self.eid,self.store,len(DATA),[DATA],correlation_id="")
            self.assertIsNone(ar._index(c,self.f.p,self.eid))
            # Unreferenced CAS bytes are safe but retained for later GC.
            with self.assertRaises(ArtifactError): self.read(c)
    def test_actual_hidden_run_access_denied_to_viewer(self):
        from tracefault.core.contracts import RunManifest,CaseRecord
        from tracefault.datasets.contracts import DatasetDraft
        from tracefault.datasets.registry import publish,canonical_digest
        f=self.f
        with self.engine.begin() as c:
            membership=t["project_memberships"]
            c.execute(membership.update().where(membership.c.project_id==f.p,membership.c.user_id==f.actor.user_id).values(role="ADMIN"))
            payload=f.draft.model_dump(mode="json")
            payload["version"]="hidden-v1"
            for case in payload["cases"]: case["split"]="HOLDOUT"
            draft=DatasetDraft.model_validate(payload)
            f.dv=publish(c,f.actor,f.p,"hidden-data",draft,correlation_id="hidden")
            policy=c.scalar(select(t["experiments"].c.policy_id).where(t["experiments"].c.id==f.exp))
            f.exp=f.add(c,"experiments",dataset_version_id=f.dv,policy_id=policy,name="hidden",specification={})
            payload=f.m.model_dump(mode="json")
            payload["run_id"]=str(uuid4())
            payload["dataset"]={"id":str(f.dv),"sha256":canonical_digest(draft),"split":"HOLDOUT"}
            f.m=RunManifest.model_validate(payload)
            f.schedule(c,idempotency_key="hidden")
            for revision,state in enumerate(("VALIDATING","QUEUED","PREPARING_ENV","RUNNING","ASSESSING","PERSISTING")): f.step(c,state,revision)
            payload=f.case("a").model_dump(mode="json");payload["split"]="HOLDOUT";payload["evidence"][0]["sha256"]=H
            record=CaseRecord.model_validate(payload);eid=record.evidence[0].evidence_id
            record_case(c,f.actor,f.p,record,correlation_id="record-hidden")
            ar.attach(c,f.actor,f.p,eid,self.store,len(DATA),[DATA],correlation_id="attach-hidden")
            self.assertEqual(ar.read(c,f.actor,f.p,eid,self.store,correlation_id="read-admin"),DATA)
            with self.assertRaises(AuthorizationError):
                ar.read(c,f.viewer,f.p,eid,self.store,correlation_id="hidden-denied")
            with self.assertRaises(AuthorizationError):
                self.signer.issue(c,f.viewer,f.p,eid,correlation_id="hidden-ticket-denied")
            f.finish(c)
            with self.assertRaises(AuthorizationError):
                ar.export_index(c,f.viewer,f.p,f.m.run_id,self.store,correlation_id="hidden-export-denied")

    def test_sealed_split_cannot_be_reclassified(self):
        # Exercise scoped evidence policy using the existing synthetic fixture:
        # legacy direct SQL fixture changes split only before registering bytes.
        # A separate authorized admin hidden-run test is deferred to end-to-end.
        with self.engine.begin() as c:
            self.attach(c)
            # Mocking is not used: sealed case split cannot be changed by DML.
            d=t["dataset_cases"]
            with self.assertRaises(IntegrityError):
                with c.begin_nested(): c.execute(d.update().where(d.c.dataset_version_id==self.f.dv).values(split="HOLDOUT"))
            self.assertEqual(self.read(c),DATA)

if __name__=="__main__": unittest.main(verbosity=2)
