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

    def test_reviewed_durable_counterfactual_and_release_block(self):
        v=self.publish();e=self.create(v).json()["experiment_id"]
        r=self.call("POST","/runs",body={"experiment_id":e},key="baseline").json()
        rid=r["run_id"]
        worker=jobs.Worker(self.engine,self.wakeups,"reviewed-replay",lambda engine,lease:handle(engine,lease,self.store))
        def finish(run):
            for _ in range(12):
                worker.tick()
                if self.call("GET",f"/runs/{run}").json()["status"]=="COMPLETED":break
            status=self.call("GET",f"/runs/{run}").json()
            self.assertEqual(status["status"],"COMPLETED",status)
        finish(rid)
        cases=self.call("GET",f"/runs/{rid}/cases").json()["items"]
        target=next(x["id"] for x in cases if x["oracle_verdict"]=="FAIL")
        healthy=next(x["id"] for x in cases if x["oracle_verdict"]=="PASS")
        self.assertEqual(self.call("POST","/hypotheses",body={"case_execution_id":healthy}).status_code,409)
        self.assertEqual(self.call("POST","/hypotheses",role="VIEWER",body={"case_execution_id":target}).status_code,403)
        proposal=self.call("POST","/hypotheses",body={"case_execution_id":target})
        self.assertEqual(proposal.status_code,201,proposal.text)
        plan=proposal.json();hid=plan["hypothesis_id"];path=f"/hypotheses/{hid}"
        self.assertEqual(self.call("POST",path+"/replays").status_code,403)
        review={"plan_sha256":plan["plan_sha256"],"approved":True}
        self.assertEqual(self.call("POST",path+"/review",body=review).status_code,403)
        self.assertEqual(self.call("POST",path+"/review",role="REVIEWER",body=review|{"plan_sha256":"0"*64}).status_code,409)
        self.assertEqual(self.call("POST",path+"/review",role="FOREIGN",body=review).status_code,403)
        self.assertEqual(self.call("POST",path+"/review",role="REVIEWER",body=review).status_code,200)
        self.assertEqual(self.call("POST",path+"/review",role="REVIEWER",body=review|{"approved":False}).status_code,409)
        self.assertEqual(self.call("POST",path+"/replays",role="REVIEWER").status_code,403)
        response=self.call("POST",path+"/replays")
        self.assertEqual(response.status_code,202,response.text)
        replays=response.json()
        self.assertEqual(set(replays),{"candidate","negative"})
        self.assertEqual(self.call("POST",path+"/replays").json(),replays)
        self.assertEqual(self.call("POST",path+"/comparison").status_code,409)
        for variant in ("candidate","negative"):finish(replays[variant]["run_id"])
        result=self.call("POST",path+"/comparison")
        self.assertEqual(result.status_code,200,result.text)
        summary=result.json()
        self.assertEqual(summary["classification"],"INTERVENTION_SUPPORTED")
        self.assertEqual(summary["candidate_passes"],2);self.assertEqual(summary["regressions"],0)
        self.assertFalse(summary["release_eligible"])
        self.assertEqual(self.call("POST",path+"/comparison").json(),summary)
        focused=next(x for x in summary["pairs"] if x["target"])
        self.assertEqual([focused[k]["verdict"] for k in ("baseline","candidate","negative")],["FAIL","PASS","FAIL"])
        gates=self.call("GET","/release-gates",role="REVIEWER").json()["items"]
        self.assertEqual(len(gates),1);self.assertEqual(gates[0]["criteria"]["status"],"BLOCKED")
        gp=f"/release-gates/{gates[0]['id']}";decision={"decision":"BLOCKED","comparison_sha256":gates[0]["criteria"]["fixture_comparison_sha256"]}
        self.assertEqual(self.call("POST",gp+"/decision",body=decision).status_code,403)
        self.assertEqual(self.call("POST",gp+"/decision",role="REVIEWER",body=decision|{"decision":"APPROVED"}).status_code,422)
        self.assertEqual(self.call("POST",gp+"/decision",role="REVIEWER",body=decision|{"comparison_sha256":"0"*64}).status_code,409)
        self.assertEqual(self.call("POST",gp+"/decision",role="REVIEWER",body=decision).status_code,200)
        self.assertEqual(self.call("POST",gp+"/decision",role="REVIEWER",body=decision|{"decision":"REJECTED"}).status_code,409)
        exported=self.call("GET",gp+"/export",role="VIEWER")
        self.assertEqual(exported.status_code,200);self.assertEqual(hashlib.sha256(exported.content).hexdigest(),exported.headers["x-content-sha256"])
        self.assertEqual(exported.json()["decisions"][0]["decision"],"BLOCKED")
        self.assertEqual(self.call("GET",gp+"/export",role="FOREIGN").status_code,403)
        cross=self.client.post(f"/api/v1/projects/{self.p}"+gp+"/decision",headers=self.headers("REVIEWER")|{"Origin":"https://foreign.invalid","Sec-Fetch-Site":"cross-site"},json=decision)
        self.assertEqual(cross.status_code,403);self.assertEqual(cross.json()["code"],"CROSS_ORIGIN_DENIED")
        self.assertEqual(self.call("GET","/release-gates",role="FOREIGN").status_code,403)
        self.assertEqual(self.call("GET","/hypotheses",role="FOREIGN").status_code,403)
        with self.engine.connect() as c:
            for variant,state in replays.items():
                run=c.execute(select(t["runs"]).where(t["runs"].c.id==__import__("uuid").UUID(state["run_id"]))).mappings().one()
                self.assertEqual(run["mode"],"COUNTERFACTUAL_REPLAY")
                self.assertEqual(str(run["source_run_id"]),rid)
                self.assertEqual(c.scalar(select(t["run_jobs"].c.attempt).where(t["run_jobs"].c.run_id==run["id"])),1)
        dest=os.environ.get("TRACEFAULT_WORKBENCH_EVIDENCE")
        if dest:Path(dest,"reviewed-replays.json").write_text(json.dumps({"plan":plan,"replays":replays,"comparison":summary,"gates":gates},default=str,indent=2,sort_keys=True)+"\n")
        print("TF070/071: reviewed two real queued counterfactual jobs, negative control retained failure, paired coverage and release BLOCKED verified",flush=True)

    def test_concurrent_submission_recovery_and_throughput(self):
        from concurrent.futures import ThreadPoolExecutor
        from statistics import median
        from time import monotonic,perf_counter
        from uuid import UUID
        v=self.publish();e=self.create(v).json()["experiment_id"]
        keys=["load-"+str(i) for i in range(12)]
        def submit(key):
            start=perf_counter();r=self.call("POST","/runs",body={"experiment_id":e},key=key)
            self.assertEqual(r.status_code,202,r.text)
            return r.json()["run_id"],(perf_counter()-start)*1000
        with ThreadPoolExecutor(max_workers=4) as pool:attempts=list(pool.map(submit,keys+keys))
        ids=[x[0] for x in attempts]
        self.assertEqual(ids[:12],ids[12:]);self.assertEqual(len(set(ids)),12)
        # Drop Redis hints, lease a real job, simulate worker death by expiring
        # its durable lease, then use the existing recovery and reconciliation.
        self.redis.delete(self.wakeups.key)
        with self.engine.begin() as c:
            lease=jobs.claim(c,UUID(ids[0]),"lost-worker",lease_seconds=30)
            self.assertIsNotNone(lease)
            c.execute(t["run_jobs"].update().where(t["run_jobs"].c.run_id==lease.run_id)
                      .values(lease_until=text("clock_timestamp() - interval '1 second'")))
            self.assertGreaterEqual(jobs.recover_expired(c),1)
        with self.engine.begin() as c:
            with self.assertRaises(jobs.LeaseLost):jobs.heartbeat(c,lease)
            c.execute(t["run_jobs"].update().where(t["run_jobs"].c.run_id==lease.run_id)
                      .values(available_at=text("clock_timestamp()")))
        worker=jobs.Worker(self.engine,self.wakeups,"recovery-worker",lambda engine,l:handle(engine,l,self.store))
        start=monotonic()
        for _ in range(40):
            worker.tick()
            with self.engine.connect() as c:
                rows=c.execute(select(t["runs"].c.status).where(t["runs"].c.id.in_([UUID(x) for x in ids[:12]]))).scalars().all()
            if rows.count("COMPLETED")==12:break
        elapsed=monotonic()-start
        self.assertEqual(rows.count("COMPLETED"),12)
        self.assertEqual(self.redis.llen(self.wakeups.key),0,"reconciliation must not accumulate stale duplicate hints")
        with self.engine.connect() as c:
            attempts_db=c.execute(select(t["run_jobs"].c.run_id,t["run_jobs"].c.attempt,t["run_jobs"].c.status).where(t["run_jobs"].c.run_id.in_([UUID(x) for x in ids[:12]]))).all()
            case_count=c.scalar(select(__import__("sqlalchemy").func.count()).select_from(t["case_executions"]).where(t["case_executions"].c.run_id.in_([UUID(x) for x in ids[:12]])))
        self.assertEqual(case_count,24)
        self.assertEqual({str(r.run_id):r.attempt for r in attempts_db},{i:2 if i==ids[0] else 1 for i in ids[:12]})
        self.assertTrue(all(r.status=="DONE" for r in attempts_db))
        import platform
        report={"requests":24,"unique_jobs":12,"duplicate_requests":12,"persisted_cases":24,"recovered_leases":1,
                "worker_elapsed_seconds":elapsed,"jobs_per_second":12/elapsed,"submission_median_ms":median(x[1] for x in attempts),
                "submission_max_ms":max(x[1] for x in attempts),"cpu_count":os.cpu_count(),"platform":platform.platform(),
                "scope":"SINGLE_WORKER_SYNTHETIC_CI_MEASUREMENT_NOT_PRODUCTION_CAPACITY"}
        dest=os.environ.get("TRACEFAULT_WORKBENCH_EVIDENCE")
        if dest:Path(dest,"operations-load.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
        print("TF073 measured fixture operations:",json.dumps(report,sort_keys=True),flush=True)

if __name__=="__main__":unittest.main(verbosity=2)
