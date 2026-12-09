"""Actual loopback HTTP, adapter lifecycle and PostgreSQL gateway tests."""
import json,os,threading,unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from uuid import uuid4
from sqlalchemy import select,text
from tracefault.core.contracts import RunManifest,ExperimentMode
from tracefault.sut.contracts import Request,Observation,AdapterFailure
from tracefault.sut.runner import Adapter,execute
from tracefault.sut.adapters import FixtureAdapter,ReplayAdapter
from tracefault.sut.live import HTTPAdapter
from tracefault.sut.gateway import LiveGateway
from tracefault.sut.replay import RecordedSource
from tracefault.traces.capture import Capture
from tracefault.db.models import tables as t
from tracefault.db.session import make_engine
from tracefault.execution import jobs,budgets
from tracefault.artifacts.registry import attach
import test_run_lifecycle as fixtures
import test_artifact_store as artifacts

class Server(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(data)
        code,body=self.server.response
        self.send_response(code);self.end_headers()
        self.wfile.write(body)

class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=make_engine(os.environ["TRACEFAULT_TEST_DATABASE_URL"])
        with cls.engine.connect() as c:
            if c.scalar(text("select current_database()"))!="tracefault_test" or c.scalar(text("select version_num from alembic_version"))!="0008": raise RuntimeError("dedicated revision 0008 required")
        with cls.engine.begin() as c: jobs.configure_pool(c,"adapter-provider",8)
        cls.server=ThreadingHTTPServer(("127.0.0.1",0),Server)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.url="http://127.0.0.1:"+str(cls.server.server_port)
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.engine.dispose()
    def setUp(self):
        self.f=fixtures.LifecycleTests("test_idempotent_schedule_and_conflicting_payload");self.f.engine=self.engine;self.f.setUp()
        with self.engine.connect() as c:
            case_id=c.scalar(select(t["dataset_cases"].c.id).where(t["dataset_cases"].c.dataset_version_id==self.f.dv,t["dataset_cases"].c.case_key=="a"))
        self.req=Request(dataset_case_id=case_id,case_key="a",prompt="a")
        self.server.calls=[];self.server.response=(200,b'{"output":{"actual":3}}')
    def capture(self,m=None):
        m=m or self.f.m
        cap=Capture(self.f.p,m.run_id,self.req.dataset_case_id);self.addCleanup(cap.close)
        return cap
    def run_adapter(self,a,m=None):
        m=m or self.f.m
        return execute(a,m,self.req,self.capture(m))
    def live(self,provider=True):
        f=self.f;payload=f.m.model_dump(mode="json");payload["execution_mode"]="LIVE"
        if provider: payload["runtime"].update(provider="adapter-provider",model="test-model",prompt_hash="a"*64,budget_usd="0.001")
        f.m=RunManifest.model_validate(payload)
        with self.engine.begin() as c:
            if provider: budgets.configure(c,f.p,"adapter-provider",1000,100)
            f.schedule(c);f.step(c,"VALIDATING",0)
            jobs.enqueue(c,f.actor,f.p,f.m.run_id,expected_revision=1,correlation_id="enqueue")
            lease=jobs.claim(c,f.m.run_id,"adapter-worker")
            jobs.advance(c,lease,"PREPARING_ENV");jobs.advance(c,lease,"RUNNING")
        self.addCleanup(self.cancel_job,lease)
        return lease
    def cancel_job(self,lease):
        with self.engine.begin() as c:
            r=c.execute(select(t["runs"].c.status,t["runs"].c.revision).where(t["runs"].c.id==lease.run_id)).one()
            if r.status=="RUNNING": jobs.cancel(c,self.f.actor,self.f.p,lease.run_id,r.revision)
    def http(self,lease,**kw):
        g=LiveGateway(self.engine,lease,max_cost_micros=600,max_tokens=60,**kw)
        return HTTPAdapter("reference","v1",self.url,g,allow_loopback=True)
    def test_fixture_explicit_provenance_and_no_fallback(self):
        result=self.run_adapter(FixtureAdapter("reference","v1",{"a":{"actual":3}}))
        self.assertEqual(result.status,"COMPLETED")
        self.assertEqual(result.provenance,"SYNTHETIC_FIXTURE")
        self.assertEqual(result.observation.output,{"actual":3})
        missing=self.run_adapter(FixtureAdapter("reference","v1",{}))
        self.assertEqual(missing.status,"SUT_UNAVAILABLE")
        self.assertIsNone(missing.observation)
        self.assertEqual(self.server.calls,[])
    def test_mode_and_identity_mismatch(self):
        result=self.run_adapter(FixtureAdapter("wrong","v1",{}))
        self.assertEqual(result.failures[0].code,"IDENTITY_MISMATCH")
        payload=self.f.m.model_dump(mode="json");payload["execution_mode"]="LIVE"
        m=RunManifest.model_validate(payload)
        result=self.run_adapter(FixtureAdapter("reference","v1",{"a":1}),m)
        self.assertEqual(result.failures[0].code,"MODE_UNSUPPORTED")
        self.assertFalse(result.invocation_attempted)
    def test_cleanup_on_prepare_invoke_observe_and_restore_failure(self):
        for stage in ("prepare","invoke","observe","cleanup"):
            calls=[]
            class Broken(Adapter):
                modes=frozenset({ExperimentMode.FIXTURE})
                def prepare(self,*_):
                    calls.append("prepare")
                    if stage=="prepare": raise RuntimeError("secret")
                    return {}
                def invoke(self,*_):
                    calls.append("invoke")
                    if stage=="invoke": raise RuntimeError("secret")
                    return 1
                def observe(self,*_):
                    calls.append("observe")
                    if stage=="observe": raise RuntimeError("secret")
                    return Observation(output=1)
                def cleanup(self,*_):
                    calls.append("cleanup")
                    if stage=="cleanup": raise RuntimeError("secret")
            result=self.run_adapter(Broken("reference","v1"))
            self.assertEqual(calls[-1],"cleanup")
            self.assertEqual(result.status,"HARNESS_FAILURE")
            self.assertNotIn("secret",result.model_dump_json())
    def test_actual_http_with_committed_budget_and_measured_usage(self):
        lease=self.live()
        def usage(data):
            # Controlled test server supplies synthetic measured usage; not real billing.
            return ("0.0002",10,10)
        result=self.run_adapter(self.http(lease,usage_parser=usage))
        self.assertEqual(result.status,"COMPLETED")
        self.assertEqual(result.provenance,"ACTUAL_INVOCATION")
        self.assertEqual(result.observation.output,{"actual":3})
        self.assertEqual(len(self.server.calls),1)
        with self.engine.connect() as c:
            row=c.execute(select(t["usage_reservations"]).where(t["usage_reservations"].c.run_id==lease.run_id)).mappings().one()
            self.assertEqual((row["status"],row["actual_micros"],row["actual_tokens"]),("SETTLED",200,20))
        duplicate=self.run_adapter(self.http(lease,usage_parser=usage))
        self.assertEqual(duplicate.failures[0].code,"BUDGET_DENIED")
        self.assertEqual(len(self.server.calls),1)
        print("actual_loopback_sut_invocation_verified=true",flush=True)
    def test_unknown_usage_stays_reserved(self):
        lease=self.live()
        result=self.run_adapter(self.http(lease))
        self.assertEqual(result.status,"COMPLETED")
        self.assertIsNone(result.observation.provider_usage.actual_cost_usd)
        with self.engine.connect() as c:
            self.assertEqual(c.scalar(select(t["usage_reservations"].c.status).where(t["usage_reservations"].c.run_id==lease.run_id)),"RESERVED")
    def test_overrun_is_failure_and_is_persisted(self):
        lease=self.live()
        result=self.run_adapter(self.http(lease,usage_parser=lambda _:("0.0007",10,10)))
        self.assertEqual(result.failures[0].code,"PROVIDER_OVERRUN")
        with self.engine.connect() as c:
            self.assertEqual(c.scalar(select(t["usage_reservations"].c.status).where(t["usage_reservations"].c.run_id==lease.run_id)),"OVERRUN")
    def test_auth_denial_never_becomes_completed(self):
        lease=self.live()
        self.server.response=(403,b'{"output":"denied"}')
        result=self.run_adapter(self.http(lease))
        self.assertEqual(result.status,"AUTH_FAILURE")
        self.assertIsNone(result.observation)
    def test_rate_limit_and_no_implicit_retry(self):
        lease=self.live(False)
        self.server.response=(429,b'{}')
        self.assertEqual(self.run_adapter(self.http(lease)).status,"RATE_LIMITED")
        self.server.response=(200,b'{"output":1}')
        self.assertEqual(self.run_adapter(self.http(lease)).failures[0].code,"BUDGET_DENIED")
        self.assertEqual(len(self.server.calls),1)
    def test_invalid_response(self):
        lease=self.live(False)
        self.server.response=(200,b'not json')
        self.assertEqual(self.run_adapter(self.http(lease)).failures[0].code,"RESPONSE_INVALID")
    def test_response_limit(self):
        lease=self.live(False)
        self.server.response=(200,b'x'*1025)
        adapter=HTTPAdapter("reference","v1",self.url,LiveGateway(self.engine,lease),allow_loopback=True,max_bytes=1024)
        self.assertEqual(self.run_adapter(adapter).failures[0].code,"RESPONSE_TOO_LARGE")
    def test_unfrozen_parameters_rejected(self):
        lease=self.live(False)
        self.req=Request(dataset_case_id=self.req.dataset_case_id,case_key="a",prompt="a",parameters={"unfrozen":True})
        self.assertEqual(self.run_adapter(self.http(lease)).status,"CANCELLED")
        self.assertEqual(self.server.calls,[])
    def test_cancelled_lease_prevents_network_request(self):
        lease=self.live()
        self.cancel_job(lease)
        result=self.run_adapter(self.http(lease))
        self.assertEqual(result.status,"CANCELLED")
        self.assertEqual(self.server.calls,[])
    def test_wrong_case_prompt_prevents_network_request(self):
        lease=self.live()
        self.req=Request(dataset_case_id=self.req.dataset_case_id,case_key="a",prompt="different")
        self.assertEqual(self.run_adapter(self.http(lease)).status,"CANCELLED")
        self.assertEqual(self.server.calls,[])
    def test_replay_uses_verified_recorded_artifact(self):
        f=artifacts.IndexTests("test_attach_read_and_replay");f.engine=self.engine;f.setUp();self.addCleanup(f.doCleanups)
        self.f=f.f
        with self.engine.begin() as c:
            case_id=c.scalar(select(t["case_executions"].c.case_id).where(t["case_executions"].c.id==f.ce))
            f.attach(c);f.f.finish(c)
        self.req=Request(dataset_case_id=case_id,case_key="a",prompt="a")
        payload=self.f.m.model_dump(mode="json");payload.update(run_id=str(uuid4()),execution_mode="RECORDED_REPLAY",source_run_id=str(self.f.m.run_id))
        m=RunManifest.model_validate(payload)
        source=RecordedSource(self.engine,self.f.actor,f.store,f.eid)
        # Existing artifact fixture stores {"value":1}, not an observation envelope.
        result=self.run_adapter(ReplayAdapter("reference","v1",source),m)
        self.assertEqual(result.failures[0].code,"REPLAY_INVALID")
        # A valid source must actually contain a stored observation envelope.
        self.assertEqual(self.server.calls,[])
        f.store._path(self.f.p,artifacts.H).unlink()
        result=self.run_adapter(ReplayAdapter("reference","v1",source),m)
        self.assertEqual(result.failures[0].code,"REPLAY_UNAVAILABLE")
    def test_real_replay_of_valid_envelope(self):
        import hashlib,tempfile
        from tracefault.artifacts.store import FileStore
        from tracefault.core.contracts import CaseRecord
        from tracefault.execution.lifecycle import record_case
        f=self.f;data=b'{"output":{"observed":7}}';digest=hashlib.sha256(data).hexdigest()
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);store=FileStore(tmp.name)
        payload=f.case("a").model_dump(mode="json");payload["evidence"][0]["sha256"]=digest
        record=CaseRecord.model_validate(payload);eid=record.evidence[0].evidence_id
        with self.engine.begin() as c:
            f.persist_stage(c)
            record_case(c,f.actor,f.p,record,correlation_id="record")
            attach(c,f.actor,f.p,eid,store,len(data),[data],correlation_id="attach")
            f.finish(c)
        payload=f.m.model_dump(mode="json");payload.update(run_id=str(uuid4()),execution_mode="RECORDED_REPLAY",source_run_id=str(f.m.run_id))
        m=RunManifest.model_validate(payload)
        result=self.run_adapter(ReplayAdapter("reference","v1",RecordedSource(self.engine,f.actor,store,eid)),m)
        self.assertEqual(result.status,"COMPLETED")
        self.assertEqual(result.provenance,"RECORDED_ARTIFACT")
        self.assertEqual(result.observation.output,{"observed":7})
        self.assertEqual(result.observation.source_sha256,digest)
        self.req=Request(dataset_case_id=self.req.dataset_case_id,case_key="a",prompt="changed")
        result=self.run_adapter(ReplayAdapter("reference","v1",RecordedSource(self.engine,f.actor,store,eid)),m)
        self.assertEqual(result.failures[0].code,"REPLAY_UNAVAILABLE")
        self.assertEqual(self.server.calls,[])
    def test_cancel_before_prepare(self):
        cap=self.capture()
        result=execute(FixtureAdapter("reference","v1",{"a":1}),self.f.m,self.req,cap,cancelled=lambda:True)
        self.assertEqual(result.status,"CANCELLED")
        self.assertFalse(result.invocation_attempted)
    def test_injection_restored_even_on_failure(self):
        calls=[]
        class Mutating(FixtureAdapter):
            modes=frozenset({ExperimentMode.FAULT_INJECTED})
            def inject(self,*_): calls.append("inject");raise RuntimeError("controlled")
            def restore(self,*_): calls.append("restore")
            def cleanup(self,*_): calls.append("cleanup")
        payload=self.f.m.model_dump(mode="json");payload.update(execution_mode="FAULT_INJECTED",
            mutation={"id":"test","target":"fixture","operator":"controlled","validity":"INCONCLUSIVE"})
        m=RunManifest.model_validate(payload)
        result=self.run_adapter(Mutating("reference","v1",{}),m)
        self.assertEqual(calls,["inject","restore","cleanup"])
        self.assertEqual(result.status,"HARNESS_FAILURE")
        self.assertFalse(result.invocation_attempted)

if __name__=="__main__": unittest.main(verbosity=2)
