"""TF016 actual SDK spans, conservative redaction and PostgreSQL linkage."""
import json,os,unittest
from uuid import uuid4
from sqlalchemy import select,text
from sqlalchemy.exc import IntegrityError
from tracefault.traces.capture import Capture
from tracefault.traces.redaction import sanitize,Gap
from tracefault.traces import registry
from tracefault.db.migrate import migrate
from tracefault.db.session import make_engine
from tracefault.db.models import tables as t
from tracefault.auth.rbac import AuthorizationError
import test_artifact_store as fixtures

CANARIES=["person@example.invalid","Bearer fake-secret-canary","synthetic-phone-5550123","private prompt canary","postgres://fake:pass@invalid/db","synthetic-exception-secret"]

class CaptureTests(unittest.TestCase):
    def make(self):
        c=Capture(uuid4(),uuid4(),uuid4())
        self.addCleanup(c.close)
        return c
    def test_actual_sdk_parent_context_and_timing(self):
        c=self.make()
        with c.span("CASE",{"domain":"RAG","mode":"FIXTURE"}):
            with c.span("RETRIEVE",{"retrieved_count":3}): pass
            with c.span("GENERATE",{"output_tokens":8}): pass
        root,a,b=c.records()
        self.assertIsNone(root.parent_id)
        self.assertEqual({a.parent_id,b.parent_id},{root.span_id})
        self.assertEqual(len({x.trace_id for x in (root,a,b)}),1)
        self.assertEqual(len({x.span_id for x in (root,a,b)}),3)
        self.assertTrue(all(root.start_ns<=x.start_ns<=x.end_ns<=root.end_ns for x in (a,b)))
        self.assertEqual(root.attributes,{"domain":"RAG","mode":"FIXTURE"})
        print("actual_otel_parent_context_verified=true",flush=True)
    def test_secrets_pii_and_exception_never_exported(self):
        c=self.make()
        with c.span("CASE",{"authorization":CANARIES[1],"email":CANARIES[0],CANARIES[2]:1,"url":CANARIES[4],"nested":{"prompt":CANARIES[3]}},payload_withheld=True):
            with self.assertRaises(RuntimeError):
                with c.span("EXECUTE",{"domain":CANARIES[0],"http_status":401}):
                    raise RuntimeError(CANARIES[5])
        spans=c.exporter.get_finished_spans()
        exported="".join(s.to_json() for s in spans)
        for secret in CANARIES: self.assertNotIn(secret,exported)
        records=c.records()
        self.assertIn(Gap.ATTRIBUTE_REDACTED,records[0].missing_evidence)
        self.assertIn(Gap.PAYLOAD_WITHHELD,records[0].missing_evidence)
        self.assertIn(Gap.STAGE_FAILED,records[1].missing_evidence)
        self.assertEqual(records[1].status,"ERROR")
        self.assertTrue(all(not s.events and not s.status.description for s in spans))
    def test_types_and_unknowns_fail_closed(self):
        safe,gaps=sanitize({"http_status":True,"retry_count":-1,"domain":"SQL","input_tokens":None,"cache_hit":False,"extra":"hidden"})
        self.assertEqual(safe,{"domain":"SQL","cache_hit":False})
        self.assertEqual(set(gaps),{Gap.ATTRIBUTE_REDACTED,Gap.ATTRIBUTE_MISSING})
        self.assertEqual(sanitize({str(i):i for i in range(65)})[0],{})
    def test_isolated_roots_and_no_ambient_context(self):
        a,b=self.make(),self.make()
        with a.span("CASE"):
            with b.span("CASE"): pass
        self.assertNotEqual(a.records()[0].trace_id,b.records()[0].trace_id)
        self.assertIsNone(b.records()[0].parent_id)
    def test_one_root_and_bounded_spans(self):
        c=self.make()
        with self.assertRaises(ValueError):
            with c.span("EXECUTE"): pass
        with c.span("CASE"):
            for _ in range(127):
                with c.span("EXECUTE"): pass
            with self.assertRaises(ValueError):
                with c.span("EXECUTE"): pass
            with self.assertRaises(ValueError): c.records()
        self.assertEqual(len(c.records()),128)
        with self.assertRaises(ValueError):
            with c.span("CASE"): pass

class PersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        cls.engine=make_engine(cls.url)
        with cls.engine.connect() as c:
            if c.scalar(text("select current_database()"))!="tracefault_test" or c.scalar(text("select version_num from alembic_version"))!="0007": raise RuntimeError("dedicated revision 0007 required")
            print("trace_postgres_server="+c.scalar(text("select version()")),flush=True)
        migrate(cls.url,"0008")
    @classmethod
    def tearDownClass(cls): cls.engine.dispose()
    def setUp(self):
        self.f=fixtures.IndexTests("test_attach_read_and_replay")
        self.f.engine=self.engine;self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.actor=self.f.f.actor;self.viewer=self.f.f.viewer;self.p=self.f.f.p;self.run=self.f.f.m.run_id;self.ce=self.f.ce
    def capture(self,links=(),project=None,dataset_case_id=None):
        with self.engine.connect() as c:
            expected=c.scalar(select(t["case_executions"].c.case_id).where(t["case_executions"].c.id==self.ce))
        cap=Capture(project or self.p,self.run,dataset_case_id or expected)
        self.addCleanup(cap.close)
        with cap.span("CASE",{"domain":"SQL"},payload_withheld=True):
            with cap.span("ORACLE",{"outcome":"PASS","authorization":CANARIES[1]},evidence_ids=links,
                missing=() if links else (Gap.EVIDENCE_UNAVAILABLE,)): pass
        return cap
    def persist(self,c,cap):
        return registry.persist(c,self.actor,self.p,self.ce,cap,self.f.store)
    def test_persist_read_lineage_and_no_secrets(self):
        with self.engine.begin() as c:
            self.f.attach(c)
            cap=self.capture([self.f.eid])
            ids=self.persist(c,cap)
            rows=registry.read(c,self.viewer,self.p,self.ce,cap.correlation_id)
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[1]["parent_span_id"],str(ids[0]))
            self.assertEqual(rows[1]["evidence_ids"],[str(self.f.eid)])
            self.assertEqual(rows[0]["trace_id"],rows[1]["trace_id"])
            self.assertEqual(rows[0]["correlation_id"],str(cap.correlation_id))
            self.assertNotIn(CANARIES[1],json.dumps(rows))
            self.assertIn("ATTRIBUTE_REDACTED",rows[1]["missing_evidence"])
            a=t["audit_events"]
            self.assertCountEqual(c.execute(select(a.c.action).where(a.c.project_id==self.p,a.c.correlation_id==str(cap.correlation_id))).scalars().all(),["TRACE_PERSISTED","TRACE_READ"])
    def test_missing_evidence_explicit(self):
        with self.engine.begin() as c:
            cap=self.capture()
            self.persist(c,cap)
            rows=registry.read(c,self.viewer,self.p,self.ce,cap.correlation_id)
            self.assertIn("EVIDENCE_UNAVAILABLE",rows[1]["missing_evidence"])
            self.assertEqual(rows[1]["evidence_ids"],[])
    def test_unbacked_or_foreign_link_rolls_back_trace(self):
        with self.engine.begin() as c:
            for eid in (self.f.eid,uuid4()):
                with self.assertRaises(ValueError): self.persist(c,self.capture([eid]))
            self.assertIsNone(c.scalar(select(t["trace_spans"].c.id).where(t["trace_spans"].c.case_execution_id==self.ce)))
    def test_corrupt_artifact_cannot_be_linked(self):
        from tracefault.artifacts.store import ArtifactError
        with self.engine.begin() as c:
            self.f.attach(c)
            self.f.store._path(self.p,fixtures.H).unlink()
            with self.assertRaises(ArtifactError): self.persist(c,self.capture([self.f.eid]))
            self.assertIsNone(c.scalar(select(t["trace_spans"].c.id).where(t["trace_spans"].c.case_execution_id==self.ce)))
    def test_scope_and_role_rejection(self):
        other=fixtures.fixtures.LifecycleTests("test_idempotent_schedule_and_conflicting_payload")
        other.engine=self.engine;other.setUp()
        with self.engine.begin() as c:
            cap=self.capture();self.persist(c,cap)
            with self.assertRaises(AuthorizationError): registry.read(c,other.actor,self.p,self.ce,cap.correlation_id)
            with self.assertRaises(LookupError): registry.read(c,other.actor,other.p,self.ce,cap.correlation_id)
            with self.assertRaises(AuthorizationError): registry.persist(c,self.viewer,self.p,self.ce,self.capture(),self.f.store)
            with self.assertRaises(ValueError): self.persist(c,self.capture(project=other.p))
    def test_immutable_and_terminal_guard(self):
        with self.engine.begin() as c:
            cap=self.capture();ids=self.persist(c,cap)
            for name,col in (("trace_spans","id"),("trace_identity","span_id")):
                with self.assertRaises(IntegrityError):
                    with c.begin_nested(): c.execute(t[name].delete().where(t[name].c[col]==ids[0]))
            self.f.f.finish(c)
            with self.assertRaises(ValueError): self.persist(c,self.capture())
    def test_wrong_case_within_same_run_rejected(self):
        with self.engine.begin() as c:
            other=self.f.f.case("b")
            from tracefault.execution.lifecycle import record_case
            other_id=record_case(c,self.actor,self.p,other,correlation_id="other-case")
            cap=self.capture()
            with self.assertRaises(ValueError):
                registry.persist(c,self.actor,self.p,other_id,cap,self.f.store)
            self.assertIsNone(c.scalar(select(t["trace_spans"].c.id).where(t["trace_spans"].c.case_execution_id==other_id)))
            self.persist(c,cap)

    def test_duplicate_capture_fails_atomically(self):
        with self.engine.begin() as c:
            cap=self.capture();self.persist(c,cap)
            with self.assertRaises(IntegrityError): self.persist(c,cap)
            self.assertEqual(len(registry.read(c,self.viewer,self.p,self.ce,cap.correlation_id)),2)

if __name__=="__main__": unittest.main(verbosity=2)
