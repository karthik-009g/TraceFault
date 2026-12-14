"""G8 real migrated PostgreSQL, Redis, signed JWT, durable worker and evidence."""
import hashlib,json,os,secrets,tempfile,time,unittest
from pathlib import Path
from uuid import uuid4
import jwt
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import text,select
from tracefault.api.app import create_app
from tracefault.api.workbench import Settings
from tracefault.api.fixture_profile import handle,FIXTURES
from tracefault.auth.jwt_auth import JWTConfig
from tracefault.db.migrate import migrate
from tracefault.db.session import make_engine
from tracefault.db.models import tables as t
from tracefault.execution import jobs
from tracefault.artifacts.store import FileStore

class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url=os.environ["TRACEFAULT_TEST_DATABASE_URL"];cls.engine=make_engine(url)
        with cls.engine.connect() as c:
            if c.scalar(text("select current_database()"))!="tracefault_test":raise ValueError("dedicated test database required")
        migrate(url,"0008")
        cls.redis=Redis.from_url(os.environ["TRACEFAULT_TEST_REDIS_URL"],socket_timeout=2)
        cls.wakeups=jobs.RedisWakeups(cls.redis,key="workbench:"+uuid4().hex)
        cls.temp=tempfile.TemporaryDirectory();cls.store=FileStore(Path(cls.temp.name)/"artifacts")
        cls.config=JWTConfig(secrets.token_bytes(32),"test-workbench","test-api")
        cls.app=create_app(cls.engine,cls.config,workbench=Settings(cls.store,cls.wakeups,"a"*64))
        cls.client=TestClient(cls.app)
        with cls.engine.begin() as c:jobs.configure_pool(c,"reference",2)
    @classmethod
    def tearDownClass(cls):
        cls.client.close();cls.redis.delete(cls.wakeups.key);cls.redis.close();cls.engine.dispose();cls.temp.cleanup()
    def setUp(self):
        self.p,self.other,self.tenant,self.foreign_tenant=uuid4(),uuid4(),uuid4(),uuid4()
        self.users={r:uuid4() for r in ("OPERATOR","REVIEWER","VIEWER","FOREIGN")}
        with self.engine.begin() as c:
            for tenant in (self.tenant,self.foreign_tenant):c.execute(t["tenants"].insert().values(id=tenant,name=str(tenant)))
            for project,tenant in ((self.p,self.tenant),(self.other,self.foreign_tenant)):
                c.execute(t["projects"].insert().values(id=project,name="Synthetic",slug=str(project)))
                c.execute(t["project_tenants"].insert().values(project_id=project,tenant_id=tenant))
            for role,uid in self.users.items():
                tenant=self.foreign_tenant if role=="FOREIGN" else self.tenant
                c.execute(t["users"].insert().values(id=uid,subject=str(uid)))
                c.execute(t["tenant_memberships"].insert().values(tenant_id=tenant,user_id=uid,role="MEMBER"))
                c.execute(t["project_memberships"].insert().values(project_id=self.other if role=="FOREIGN" else self.p,
                    tenant_id=tenant,user_id=uid,role="OPERATOR" if role=="FOREIGN" else role))
    def headers(self,role="OPERATOR",key=None):
        now=int(time.time())
        token=jwt.encode({"sub":str(self.users[role]),"iss":self.config.issuer,"aud":self.config.audience,
            "iat":now,"nbf":now,"exp":now+120,"role":"ADMIN"},self.config.key,algorithm="HS256")
        h={"Authorization":"Bearer "+token}
        if key:h["Idempotency-Key"]=key
        return h
    def call(self,method,suffix="",*,role="OPERATOR",body=None,key=None,project=None):
        return self.client.request(method,f"/api/v1/projects/{project or self.p}"+suffix,headers=self.headers(role,key),json=body)
    def publish(self):
        draft={"name":"fixture","dataset":{"version":"v1","domain":"SQL","source":"synthetic workbench fixture","license":"CC0","cases":[
            {"case_key":k,"split":"DEVELOPMENT","group_key":k,"prompt":v["prompt"],"expected_semantics":{"fixture":True},
             "accepted_outputs":[{"value":3 if k=="sentinel-3" else 8}],"refusal_conditions":[],"source_refs":["fixture"]}
            for k,v in FIXTURES.items()]+[{"case_key":"hidden","split":"HOLDOUT","group_key":"hidden","prompt":"HIDDEN-CANARY",
              "expected_semantics":{"hidden":True},"accepted_outputs":[1],"refusal_conditions":[],"source_refs":["fixture"]}]}}
        r=self.call("POST","/datasets",body=draft)
        self.assertEqual(r.status_code,201,r.text);return r.json()["version_id"]
    def create(self,v,key="exp"):
        return self.call("POST","/experiments",body={"dataset_version_id":v,"name":"Fixture experiment","seed":12},key=key)
    def test_actual_async_job_and_scoped_evidence(self):
        v=self.publish()
        a=self.create(v);self.assertEqual(a.status_code,201,a.text);e=a.json()["experiment_id"]
        self.assertEqual(self.create(v).json()["experiment_id"],e)
        denied=self.call("POST","/runs",role="REVIEWER",body={"experiment_id":e},key="run")
        self.assertEqual(denied.status_code,403)
        r=self.call("POST","/runs",body={"experiment_id":e},key="run")
        self.assertEqual(r.status_code,202,r.text);run=r.json()["run_id"];self.assertEqual(r.json()["status"],"QUEUED")
        self.assertEqual(self.call("POST","/runs",body={"experiment_id":e},key="run").json()["run_id"],run)
        self.assertEqual(self.call("GET",f"/runs/{run}/metrics").json()["assessed"],0)
        worker=jobs.Worker(self.engine,self.wakeups,"workbench-test",lambda engine,lease:handle(engine,lease,self.store))
        for _ in range(6):
            worker.tick()
            if self.call("GET",f"/runs/{run}").json()["status"]=="COMPLETED":break
        status=self.call("GET",f"/runs/{run}");self.assertEqual(status.json()["status"],"COMPLETED",status.text)
        metrics=self.call("GET",f"/runs/{run}/metrics").json()
        self.assertEqual((metrics["expected"],metrics["assessed"],metrics["passed"],metrics["failed"]),(2,2,1,1))
        self.assertEqual(metrics["behavioral_pass_rate"],.5)
        self.assertFalse(metrics["release_eligible"])
        cases=self.call("GET",f"/runs/{run}/cases?limit=1",role="VIEWER").json()
        self.assertTrue(cases["has_more"]);cid=cases["items"][0]["id"]
        detail=self.call("GET",f"/cases/{cid}",role="VIEWER").json()
        correlation=detail["correlation_ids"][0]
        trace=self.call("GET",f"/cases/{cid}/traces/{correlation}",role="VIEWER")
        self.assertEqual(trace.status_code,200);self.assertGreaterEqual(len(trace.json()),4)
        eid=detail["evidence"][0]["id"]
        artifact=self.call("GET",f"/artifacts/{eid}",role="VIEWER")
        self.assertEqual(artifact.status_code,200);self.assertEqual(hashlib.sha256(artifact.content).hexdigest(),artifact.headers["x-content-sha256"])
        self.assertEqual(artifact.headers["cache-control"],"no-store")
        self.assertEqual(self.call("GET",f"/artifacts/{eid}",role="FOREIGN").status_code,403)
        self.assertIn(self.call("GET",f"/artifacts/{eid}",role="FOREIGN",project=self.other).status_code,(403,404))
        index=self.call("GET",f"/runs/{run}/evidence-index",role="REVIEWER")
        self.assertEqual(index.status_code,200);self.assertEqual(json.loads(index.content.splitlines()[0])["count"],2)
        self.assertEqual(self.call("GET",f"/runs/{run}",role="FOREIGN").status_code,403)
        self.assertEqual(self.call("GET",f"/runs/{run}",role="FOREIGN",project=self.other).status_code,404)
        e2=self.create(v,key="exp2").json()["experiment_id"]
        conflict=self.call("POST","/runs",body={"experiment_id":e2},key="run")
        self.assertEqual(conflict.status_code,409)
        self.assertEqual(self.call("POST","/runs",body={"experiment_id":e},key="run").json()["status"],"COMPLETED")
        with self.engine.connect() as c:
            self.assertEqual(c.scalar(select(t["run_jobs"].c.attempt).where(t["run_jobs"].c.run_id==__import__("uuid").UUID(run))),1)
        evidence={"run_id":run,"metrics":metrics,"case":detail,"trace":trace.json(),"index_sha256":index.headers["x-content-sha256"],
                  "artifact_sha256":artifact.headers["x-content-sha256"],"job":status.json()["job"]}
        dest=os.environ.get("TRACEFAULT_WORKBENCH_EVIDENCE")
        if dest:Path(dest,"workbench-journey.json").write_text(json.dumps(evidence,indent=2,sort_keys=True)+"\n")
        print("TF065/067-069: queued 202 -> fenced Redis worker -> completed; one PASS one FAIL; trace and index verified",flush=True)
    def test_dataset_review_scope_and_validation(self):
        v=self.publish()
        visible=self.call("GET",f"/datasets/{v}",role="VIEWER");self.assertEqual(visible.status_code,200)
        self.assertNotIn("HIDDEN-CANARY",visible.text)
        self.assertEqual(self.call("GET",f"/datasets/{v}?include_hidden=true",role="OPERATOR").status_code,403)
        hidden=self.call("GET",f"/datasets/{v}?include_hidden=true",role="REVIEWER");self.assertIn("HIDDEN-CANARY",hidden.text)
        cid=hidden.json()["cases"][0]["id"]
        annotation={"rubric_sha256":"a"*64,"decision":"ACCEPT","rationale":"Synthetic review test","source_refs":["fixture"],"independence_attested":True}
        self.assertEqual(self.call("POST",f"/datasets/{v}/cases/{cid}/annotations",role="OPERATOR",body=annotation).status_code,403)
        self.assertEqual(self.call("POST",f"/datasets/{v}/cases/{cid}/annotations",role="REVIEWER",body=annotation).status_code,201)
        queue=self.call("GET",f"/datasets/{v}/review-queue",role="REVIEWER")
        self.assertEqual(sum(x["annotation_count"] for x in queue.json()["items"]),1)
        self.assertEqual(self.call("GET","/audit",role="VIEWER").status_code,403)
        self.assertEqual(self.call("GET","/audit",role="REVIEWER").status_code,200)
        self.assertEqual(self.call("POST","/experiments",role="REVIEWER",body={"dataset_version_id":v,"name":"No","seed":1},key="denied").status_code,403)
        bad=self.call("POST","/experiments",body={"dataset_version_id":v,"name":"No","seed":1,"token":"SECRET-CANARY"},key="bad")
        self.assertEqual(bad.status_code,422);self.assertNotIn("SECRET-CANARY",bad.text)
        self.assertEqual(self.client.get("/api/v1/projects",headers={"Cookie":"token=anything"}).status_code,401)
        projects=self.client.get("/api/v1/projects",headers=self.headers("VIEWER")).json()
        self.assertEqual([x["id"] for x in projects["items"]],[str(self.p)])
        self.assertIn("/api/v1/projects/{project_id}/runs",self.app.openapi()["paths"])
    def test_cancel_queued_work(self):
        v=self.publish();e=self.create(v).json()["experiment_id"]
        r=self.call("POST","/runs",body={"experiment_id":e},key="cancel").json()
        stale=self.call("POST",f"/runs/{r['run_id']}/cancel",body={"expected_revision":0})
        self.assertEqual(stale.status_code,409)
        self.assertEqual(self.call("POST",f"/runs/{r['run_id']}/cancel",role="VIEWER",body={"expected_revision":r["revision"]}).status_code,403)
        self.assertEqual(self.call("POST",f"/runs/{r['run_id']}/cancel",body={"expected_revision":r["revision"]}).json()["status"],"CANCELLED")
        self.assertEqual(self.call("GET",f"/runs/{r['run_id']}/metrics").json()["assessed"],0)
if __name__=="__main__":unittest.main(verbosity=2)
