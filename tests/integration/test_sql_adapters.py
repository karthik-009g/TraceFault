"""TF023: real local SQL, durable gateway integration and controlled HTTP contract."""
import json,os,threading,unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from uuid import uuid4
from sqlalchemy import text,select
from sqlalchemy.engine import make_url
from tracefault.core.contracts import RunManifest
from tracefault.datasets.contracts import DatasetDraft
from tracefault.datasets.registry import publish,canonical_digest
from tracefault.db.session import make_engine
from tracefault.db.migrate import migrate
from tracefault.db.models import tables as t
from tracefault.execution import jobs
from tracefault.execution.integrity import live_receipt
from tracefault.sut.contracts import Request,AdapterFailure
from tracefault.sut.gateway import LiveGateway
from tracefault.sut.runner import execute
from tracefault.traces.capture import Capture
from tracefault.sql_lab.reference import ReferenceSQL,ReferenceAdapter
from tracefault.sql_lab.askdata import AskDataAdapter,parse_response
from tracefault.sql_lab.labels import dataset
from tracefault.sql_lab.legacy_review import dataset as legacy_dataset
from tracefault.sql_lab.registry import provision
from tracefault.sql_lab.schema import MIGRATION_SHA256
from tracefault.sql_lab.seeds import SNAPSHOTS,CLOCK
import test_run_lifecycle as fixtures

class ContractServer(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path,self.headers.get("Authorization"),payload))
        code,data=self.server.response
        self.send_response(code);self.end_headers();self.wfile.write(data)

class SQLAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lab=make_engine(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"])
        with cls.lab.begin() as c:
            cls.proofs={s:provision(c,s) for s in SNAPSHOTS}
        # Separate control-plane database in the disposable G2 service.
        url=make_url(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"]).set(database="tracefault_test")
        cls.platform=make_engine(url.render_as_string(hide_password=False))
        migrate(url.render_as_string(hide_password=False),"0008")
        with cls.platform.begin() as c: jobs.configure_pool(c,"reference",8)
        cls.server=ThreadingHTTPServer(("127.0.0.1",0),ContractServer)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.url="http://127.0.0.1:"+str(cls.server.server_port)
        cls.cases=dataset();cls.legacy=legacy_dataset()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.platform.dispose();cls.lab.dispose()
    def setUp(self):
        self.server.calls=[]
        self.server.response=(200,b'{"generated_sql":"SELECT id FROM products","columns":["id","name"],"rows":[{"name":"Example","id":1}],"execution_time":0.1}')
    def run_reference(self,c,s):
        i=c.intent if hasattr(c,"intent") else c
        prompt=i.question if hasattr(c,"intent") else i.revised_question
        role=i.role.value if hasattr(c,"intent") else i.role
        split=i.split.value if hasattr(c,"intent") else i.split
        return ReferenceSQL(self.lab,s).run(c.id,prompt,seed_hash=self.proofs[s]["seed_sha256"],role=role,split=split)
    def test_all_reference_results_against_frozen_labels(self):
        checked=clarified=0
        for case in (*self.cases,*self.legacy):
            decision=case.intent.decision if hasattr(case,"intent") else case.decision
            for s in SNAPSHOTS:
                with self.subTest(case=case.id,snapshot=s):
                    observed=self.run_reference(case,s)
                    self.assertEqual(observed["target_kind"],"LOCAL_POSTGRES_REFERENCE")
                    if decision=="CLARIFY":
                        self.assertFalse(observed["sql_execution_observed"])
                        self.assertIsNone(observed["executed_statement"]);clarified+=1
                    else:
                        self.assertTrue(observed["sql_execution_observed"])
                        self.assertEqual(observed["rows"],[list(r) for r in next(e for e in case.expected if e.snapshot==s).rows])
                        checked+=1
        self.assertEqual((checked,clarified),(528,51))
        print("reference_sql_actual_queries=528 clarification_responses=51",flush=True)
    def test_reference_binding_and_no_candidate_sql(self):
        c=self.cases[0];ref=ReferenceSQL(self.lab,"shop_v1")
        args=dict(seed_hash=self.proofs["shop_v1"]["seed_sha256"],role=c.intent.role.value,split=c.intent.split.value)
        for key,prompt,kw in [(c.id,"SELECT * FROM employees",{}),("unknown",c.intent.question,{}),
                (c.id,c.intent.question,{"seed_hash":"0"*64}),(c.id,c.intent.question,{"role":"TENANT_HR"})]:
            with self.assertRaises(AdapterFailure): ref.run(key,prompt,**(args|kw))
    def scheduled(self,case_key,prompt,adapter,role="TENANT_ANALYST",split="DEVELOPMENT",*,domain="SQL",environment_override=None):
        f=fixtures.LifecycleTests("test_idempotent_schedule_and_conflicting_payload");f.engine=self.platform;f.setUp()
        draft=DatasetDraft.model_validate({"version":"adapter-v1","domain":domain,"source":"synthetic adapter verification","license":"CC0","cases":[
            {"case_key":case_key,"split":split,"group_key":case_key,"prompt":prompt,"expected_semantics":{"fixture":True},"accepted_outputs":[],"refusal_conditions":[],"source_refs":["TF023"]}]})
        with self.platform.begin() as c:
            f.dv=publish(c,f.actor,f.p,"adapter-data",draft,correlation_id="publish")
            a=f.add(c,"sut_adapters",adapter_key=adapter,capabilities={})
            f.sut=f.add(c,"sut_versions",adapter_id=a,version="v1",configuration={})
            policy=c.scalar(select(t["experiments"].c.policy_id).where(t["experiments"].c.id==f.exp))
            f.exp=f.add(c,"experiments",dataset_version_id=f.dv,policy_id=policy,name="adapter",specification={})
            p=f.m.model_dump(mode="json")
            p.update(execution_mode="LIVE",sut={"adapter":adapter,"version":"v1"},dataset={"id":str(f.dv),"sha256":canonical_digest(draft),"split":split},
                environment={"clock_utc":CLOCK.isoformat(),"role":role,"migration_hash":MIGRATION_SHA256,"seed_hash":self.proofs["shop_v1"]["seed_sha256"]})
            p["environment"].update(environment_override or {})
            f.m=RunManifest.model_validate(p)
            f.env=f.add(c,"environment_snapshots",snapshot_sha256="b"*64,manifest=f.m.environment.model_dump(mode="json"))
            f.schedule(c);f.step(c,"VALIDATING",0)
            jobs.enqueue(c,f.actor,f.p,f.m.run_id,expected_revision=1,correlation_id="enqueue")
            lease=jobs.claim(c,f.m.run_id,"sql-worker")
            jobs.advance(c,lease,"PREPARING_ENV");jobs.advance(c,lease,"RUNNING")
            case_id=c.scalar(select(t["dataset_cases"].c.id).where(t["dataset_cases"].c.dataset_version_id==f.dv))
        req=Request(dataset_case_id=case_id,case_key=case_key,prompt=prompt)
        self.addCleanup(self.cancel,f,lease)
        return f,lease,req
    def cancel(self,f,lease):
        with self.platform.begin() as c:
            row=c.execute(select(t["runs"].c.status,t["runs"].c.revision).where(t["runs"].c.id==f.m.run_id)).one()
            if row.status=="RUNNING": jobs.cancel(c,f.actor,f.p,f.m.run_id,row.revision)
    def run_adapter(self,f,req,adapter):
        cap=Capture(f.p,f.m.run_id,req.dataset_case_id)
        try: return execute(adapter,f.m,req,cap)
        finally: cap.close()
    def test_actual_reference_gateway_confirmation(self):
        case=self.cases[0];i=case.intent
        f,lease,req=self.scheduled(case.id,i.question,"sql-reference",i.role.value,i.split.value)
        adapter=ReferenceAdapter(ReferenceSQL(self.lab,"shop_v1"),LiveGateway(self.platform,lease))
        result=self.run_adapter(f,req,adapter)
        self.assertEqual(result.status,"COMPLETED")
        self.assertIsNone(result.observation.http_status)
        self.assertEqual(result.observation.output["rows"],[list(r) for r in case.expected[0].rows])
        with self.platform.connect() as c:
            self.assertTrue(live_receipt(c,f.p,f.m.run_id,req.dataset_case_id,result.observation.output,None))
        self.assertEqual(self.run_adapter(f,req,adapter).failures[0].code,"BUDGET_DENIED")
    def external(self,*,authorized=True,**kw):
        f,lease,req=self.scheduled("external","List products","askdata")
        adapter=AskDataAdapter(LiveGateway(self.platform,lease),base_url=self.url,bearer_token="synthetic-token",
            authorized_test=authorized,loopback_contract_test=True,**kw)
        return f,req,adapter
    def test_askdata_contract_and_durable_response(self):
        f,req,adapter=self.external()
        result=self.run_adapter(f,req,adapter)
        self.assertEqual(result.status,"COMPLETED")
        self.assertEqual(self.server.calls,[("/api/v1/query","Bearer synthetic-token",{"question":"List products"})])
        observed=result.observation.output
        self.assertEqual(observed["rows"],[[1,"Example"]])
        self.assertEqual(observed["target_kind"],"CONTROLLED_CONTRACT_SIMULATOR")
        self.assertEqual(observed["external_integration"],"INTEGRATION_NOT_VERIFIED")
        self.assertFalse(observed["sql_execution_observed"])
        self.assertIsNone(observed["executed_statement"])
        self.assertNotIn("synthetic-token",result.model_dump_json())
        with self.platform.connect() as c: self.assertTrue(live_receipt(c,f.p,f.m.run_id,req.dataset_case_id,observed,200))
        print("askdata_controlled_contract_verified=true external_integration=INTEGRATION_NOT_VERIFIED",flush=True)
    def test_tf028_integration_benchmark(self):
        from sql_benchmark_cases import run_benchmark
        run_benchmark(self)
    def test_tf039_rag_gateway_and_external_contract(self):
        from rag_adapter_cases import verify_rag
        verify_rag(self)
    def test_unconfigured_external_never_invokes(self):
        f,req,a=self.external(authorized=False)
        result=self.run_adapter(f,req,a)
        self.assertEqual(result.status,"SUT_UNAVAILABLE");self.assertFalse(result.invocation_attempted)
        self.assertIsNone(result.observation);self.assertEqual(self.server.calls,[])
    def test_external_status_classifications_no_fallback(self):
        for code,status in ((400,"SUT_UNAVAILABLE"),(401,"AUTH_FAILURE"),(403,"AUTH_FAILURE"),(429,"RATE_LIMITED"),(503,"SUT_UNAVAILABLE"),(302,"SUT_UNAVAILABLE")):
            f,req,a=self.external();self.server.response=(code,b'{}')
            result=self.run_adapter(f,req,a)
            self.assertEqual(result.status,status);self.assertIsNone(result.observation)
    def test_direct_answer_not_claimed_sql(self):
        f,req,a=self.external()
        self.server.response=(200,b'{"generated_sql":"","columns":["answer"],"rows":[{"answer":"clarify"}],"execution_time":0}')
        result=self.run_adapter(f,req,a)
        self.assertEqual(result.status,"COMPLETED")
        self.assertEqual(result.observation.output["outcome"],"NON_SQL_RESPONSE")
        self.assertFalse(result.observation.output["sql_execution_observed"])
    def test_malformed_response_and_bounds(self):
        f,req,a=self.external()
        self.server.response=(200,b'{"generated_sql":"SELECT 1","columns":["id"],"rows":[{"wrong":1}],"execution_time":0}')
        self.assertEqual(self.run_adapter(f,req,a).failures[0].code,"RESPONSE_INVALID")
        f,req,a=self.external(max_bytes=10)
        self.server.response=(200,b'x'*100)
        self.assertEqual(self.run_adapter(f,req,a).failures[0].code,"RESPONSE_TOO_LARGE")
    def test_nonfinite_duplicate_columns_and_untrusted_origins(self):
        for data in (b'{"generated_sql":"x","columns":[],"rows":[],"execution_time":NaN}',
            b'{"generated_sql":"x","columns":["a","a"],"rows":[],"execution_time":0}'):
            with self.assertRaises(AdapterFailure): parse_response(data,"test")
        for url in ("http://example.invalid","https://user:password@example.invalid","https://example.invalid/path"):
            with self.assertRaises(ValueError): AskDataAdapter(None,base_url=url,bearer_token="x",authorized_test=True)
if __name__=="__main__": unittest.main(verbosity=2)
