"""TF019: real fault injection at the execution boundary, not a domain benchmark."""
import json,os,socket,subprocess,sys,time,threading,unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from uuid import uuid4
from sqlalchemy import select,text
from tracefault.core.contracts import CaseRecord,RunManifest
from tracefault.execution import jobs,lifecycle,integrity
from tracefault.sut.live import HTTPAdapter
from tracefault.sut.gateway import LiveGateway
from tracefault.sut.adapters import FixtureAdapter
from tracefault.sut.runner import execute
from tracefault.db.models import tables as t
from tracefault.db.session import make_engine
import test_sut_adapters as fixtures

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls.append("POST")
        if self.server.behavior=="disconnect":
            self.connection.shutdown(socket.SHUT_RDWR);self.connection.close();return
        if self.server.behavior=="timeout": time.sleep(.5)
        code=401 if self.server.behavior=="unauthenticated" else 403 if self.server.behavior=="auth" else 503 if self.server.behavior=="provider" else 200
        try:
            self.send_response(code);self.end_headers();self.wfile.write(b'{"output":{"value":1}}')
        except OSError: pass

class IntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=make_engine(os.environ["TRACEFAULT_TEST_DATABASE_URL"])
        with cls.engine.connect() as c:
            if c.scalar(text("select current_database()"))!="tracefault_test": raise RuntimeError("dedicated DB required")
        cls.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.url="http://127.0.0.1:"+str(cls.server.server_port)
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.engine.dispose()
    def setUp(self):
        self.base=fixtures.AdapterTests("test_fixture_explicit_provenance_and_no_fallback")
        self.base.engine=self.engine;self.base.server=self.server;self.base.url=self.url
        self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.f=self.base.f;self.server.behavior="healthy"
    def invoke(self,lease,url=None,timeout=2):
        return self.base.run_adapter(HTTPAdapter("reference","v1",url or self.url,
            LiveGateway(self.engine,lease,max_cost_micros=600,max_tokens=60),allow_loopback=True,timeout=timeout))
    def failed_record(self,result):
        payload=self.f.case("a",error=True).model_dump(mode="json")
        payload.update(execution_mode="LIVE",execution_provenance="ACTUAL_INVOCATION",
            execution_status=result.status.value,request_processed=result.request_processed,
            missing_evidence=[x.model_dump(mode="json") for x in result.missing_evidence])
        return CaseRecord.model_validate(payload)
    def persist_failure(self,lease,result,status):
        self.assertEqual(result.status,status)
        self.assertIsNone(result.observation)
        called=[]
        assessment=integrity.assess(result,lambda x:called.append(x) or "PASS",
            evaluator_id="oracle",evaluator_version="a"*64,evidence_ids=[])
        self.assertEqual(assessment.verdict,"NOT_EVALUATED");self.assertEqual(called,[])
        record=self.failed_record(result)
        with self.engine.begin() as c:
            for target in ("ASSESSING","PERSISTING"): jobs.advance(c,lease,target)
            jobs.record(c,lease,record)
            self.assertEqual(jobs.finish(c,lease)["status"],"FAILED_INFRA")
            self.assertEqual(c.scalar(select(t["case_executions"].c.oracle_verdict).where(t["case_executions"].c.run_id==lease.run_id)),"NOT_EVALUATED")
        summary=integrity.summarize([record],mode="LIVE")
        self.assertIsNone(summary["pass_rate"]);self.assertEqual(summary["assessed"],0)
    def test_connection_refused_never_passes(self):
        lease=self.base.live(False)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            url="http://127.0.0.1:"+str(s.getsockname()[1])
            self.persist_failure(lease,self.invoke(lease,url),"SUT_UNAVAILABLE")
    def test_real_read_timeout_never_passes(self):
        lease=self.base.live(False);self.server.behavior="timeout"
        self.persist_failure(lease,self.invoke(lease,timeout=.1),"TIMEOUT")
    def test_actual_disconnect_never_passes(self):
        lease=self.base.live(False);self.server.behavior="disconnect"
        self.persist_failure(lease,self.invoke(lease),"SUT_UNAVAILABLE")
    def test_real_auth_denial_never_passes(self):
        lease=self.base.live(False);self.server.behavior="auth"
        self.persist_failure(lease,self.invoke(lease),"AUTH_FAILURE")
    def test_unauthenticated_401_challenge_never_passes(self):
        lease=self.base.live(False);self.server.behavior="unauthenticated"
        self.persist_failure(lease,self.invoke(lease),"AUTH_FAILURE")
    def test_provider_failure_retains_reservation(self):
        lease=self.base.live();self.server.behavior="provider"
        self.persist_failure(lease,self.invoke(lease),"SUT_UNAVAILABLE")
        with self.engine.connect() as c:
            self.assertEqual(c.scalar(select(t["usage_reservations"].c.status).where(t["usage_reservations"].c.run_id==lease.run_id)),"RESERVED")
    def test_fixture_and_legacy_not_live_metrics(self):
        result=self.base.run_adapter(FixtureAdapter("reference","v1",{"a":1}))
        self.assertEqual(result.provenance,"SYNTHETIC_FIXTURE")
        with self.assertRaises(ValueError): integrity.summarize([self.f.case()],mode="LIVE")
        with self.assertRaises(ValueError): integrity.summarize([{"classification":"LEGACY_SYNTHETIC","pass_rate":1}],mode="LIVE")
    def test_empty_denominator_is_not_green(self):
        report=integrity.summarize([],mode="LIVE")
        self.assertEqual(report["status"],"NO_EVALUATED_CASES");self.assertIsNone(report["pass_rate"])
        self.assertFalse(report["release_eligible"])
    def test_oracle_exception_and_healthy_control(self):
        result=self.base.run_adapter(FixtureAdapter("reference","v1",{"a":1}))
        def broken(_): raise RuntimeError("private details")
        args=dict(evaluator_id="oracle",evaluator_version="a"*64,evidence_ids=[uuid4()])
        error=integrity.assess(result,broken,**args)
        self.assertEqual((error.status,error.verdict,error.error),("ERROR","NOT_EVALUATED","ORACLE_ERROR"))
        self.assertEqual(integrity.assess(result,lambda x:"PASS" if x==1 else "FAIL",**args).verdict,"PASS")
    def test_oracle_error_persisted_without_assessed_verdict(self):
        result=self.base.run_adapter(FixtureAdapter("reference","v1",{"a":1}))
        def broken(_): raise RuntimeError("controlled oracle failure")
        error=integrity.assess(result,broken,evaluator_id="oracle",evaluator_version="a"*64,evidence_ids=[])
        payload=self.f.case("a").model_dump(mode="json")
        payload.update(evaluation_status="ERROR",oracle_verdict="NOT_EVALUATED",
            oracle_observations=[error.model_dump(mode="json")])
        record=CaseRecord.model_validate(payload)
        with self.engine.begin() as c:
            self.f.persist_stage(c)
            lifecycle.record_case(c,self.f.actor,self.f.p,record,correlation_id="oracle-error")
            self.assertEqual(self.f.finish(c)["status"],"FAILED_INFRA")
            actual=c.execute(select(t["case_executions"].c.evaluation_status,t["case_executions"].c.oracle_verdict)
                .where(t["case_executions"].c.run_id==self.f.m.run_id)).one()
            self.assertEqual(tuple(actual),("ERROR","NOT_EVALUATED"))
        self.assertIsNone(integrity.summarize([record],mode="FIXTURE")["pass_rate"])
    def test_failed_cleanup_cannot_confirm_observed_output(self):
        lease=self.base.live(False)
        class BrokenCleanup(HTTPAdapter):
            def cleanup(self,*args):
                super().cleanup(*args)
                raise RuntimeError("controlled cleanup failure")
        result=self.base.run_adapter(BrokenCleanup("reference","v1",self.url,
            LiveGateway(self.engine,lease),allow_loopback=True))
        self.assertEqual(result.status,"HARNESS_FAILURE")
        self.assertEqual(result.observation.output,{"value":1})
        with self.engine.begin() as c:
            for target in ("ASSESSING","PERSISTING"): jobs.advance(c,lease,target)
            with self.assertRaises(lifecycle.LifecycleConflict): jobs.record(c,lease,self.live_record(result.observation.output))
            self.assertEqual(jobs.finish(c,lease)["status"],"FAILED_INFRA")
    def test_independent_sql_boundary_witness(self):
        with self.engine.begin() as c:
            c.execute(text("create temporary table tf_boundary(price integer) on commit drop"))
            c.execute(text("insert into tf_boundary values (49),(50),(51)"))
            actual=c.execute(text("select price from tf_boundary where price > 50 order by price")).scalars().all()
            mutant=c.execute(text("select price from tf_boundary where price < 50 order by price")).scalars().all()
            equivalent=c.execute(text("select price from tf_boundary where 50 < price order by price")).scalars().all()
            self.assertEqual(actual,[51]);self.assertEqual(mutant,[49]);self.assertEqual(equivalent,actual)
    def live_record(self,output):
        p=self.f.case("a").model_dump(mode="json")
        p.update(execution_mode="LIVE",execution_provenance="ACTUAL_INVOCATION",raw_output=output,http_status=200)
        return CaseRecord.model_validate(p)
    def test_fabricated_live_output_rejected(self):
        lease=self.base.live(False)
        with self.engine.begin() as c:
            for target in ("ASSESSING","PERSISTING"): jobs.advance(c,lease,target)
            with self.assertRaises(lifecycle.LifecycleConflict): jobs.record(c,lease,self.live_record({"value":1}))
            self.assertEqual(jobs.finish(c,lease)["status"],"FAILED_INFRA")
    def test_real_observation_receipt_and_tampering(self):
        lease=self.base.live(False);result=self.invoke(lease)
        self.assertEqual(result.status,"COMPLETED")
        self.assertEqual(result.observation.output,{"value":1})
        with self.engine.begin() as c:
            for target in ("ASSESSING","PERSISTING"): jobs.advance(c,lease,target)
            with self.assertRaises(lifecycle.LifecycleConflict): jobs.record(c,lease,self.live_record({"value":99}))
            jobs.record(c,lease,self.live_record(result.observation.output))
            self.assertEqual(jobs.finish(c,lease)["status"],"PARTIAL")
    def test_actual_worker_process_death_recovers_without_live_retry(self):
        # Claim in a separate process, enter RUNNING, then kill the process.
        f=self.f;p=f.m.model_dump(mode="json");p["execution_mode"]="LIVE";f.m=RunManifest.model_validate(p)
        with self.engine.begin() as c:
            f.schedule(c);f.step(c,"VALIDATING",0)
            jobs.enqueue(c,f.actor,f.p,f.m.run_id,expected_revision=1,correlation_id="crash")
        child_code="""import os,sys,time
from uuid import UUID
from tracefault.db.session import make_engine
from tracefault.execution import jobs
e=make_engine(os.environ['TRACEFAULT_TEST_DATABASE_URL'])
with e.begin() as c:
    lease=jobs.claim(c,UUID(sys.argv[1]),'crash-child',lease_seconds=3)
    jobs.advance(c,lease,'PREPARING_ENV')
    jobs.advance(c,lease,'RUNNING')
print('claimed',flush=True)
time.sleep(60)
"""
        child=subprocess.Popen([sys.executable,"-I","-c",child_code,str(f.m.run_id)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            import select as io
            self.assertTrue(io.select([child.stdout],[],[],10)[0],"worker did not claim")
            self.assertEqual(child.stdout.readline().strip(),"claimed")
            child.kill();child.wait(timeout=5)
            self.assertNotEqual(child.returncode,0)
            time.sleep(3.2)
            with self.engine.begin() as c:
                jobs.recover_expired(c)
                run=c.scalar(select(t["runs"].c.status).where(t["runs"].c.id==f.m.run_id))
                job=c.execute(select(t["run_jobs"].c.status,t["run_jobs"].c.attempt).where(t["run_jobs"].c.run_id==f.m.run_id)).one()
                self.assertEqual((run,job.status,job.attempt),("FAILED_INFRA","DEAD",1))
                self.assertIsNone(c.scalar(select(t["case_executions"].c.id).where(t["case_executions"].c.run_id==f.m.run_id)))
            print("actual_worker_process_kill_verified=true",flush=True)
        finally:
            if child.poll() is None: child.kill();child.wait()
            child.stdout.close();child.stderr.close()

if __name__=="__main__": unittest.main(verbosity=2)
