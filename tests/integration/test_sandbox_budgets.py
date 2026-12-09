"""Actual Docker isolation and PostgreSQL budget integration; no provider calls."""
import os,time,unittest,subprocess
from uuid import uuid4
from sqlalchemy import select,text
from tracefault.db.migrate import migrate
from tracefault.db.models import tables as t
from tracefault.db.session import make_engine
from tracefault.core.contracts import RunManifest
from tracefault.execution import jobs,budgets
from tracefault.execution.sandbox import Sandbox,Limits,SandboxError,SandboxTimeout,SandboxCancelled,SandboxOutputLimit,reap_stale,run_leased
import test_run_lifecycle as fixtures

class BudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        cls.engine=make_engine(cls.url)
        with cls.engine.connect() as c:
            if c.scalar(text("select current_database()"))!="tracefault_test" or c.scalar(text("select version_num from alembic_version"))!="0005": raise RuntimeError("dedicated revision 0005 required")
        migrate(cls.url,"0006")
        with cls.engine.begin() as c: jobs.configure_pool(c,"budget-provider",8)
    @classmethod
    def tearDownClass(cls): cls.engine.dispose()
    def setUp(self):
        self.f=fixtures.LifecycleTests("test_idempotent_schedule_and_conflicting_payload")
        self.f.engine=self.engine;self.f.setUp()
        payload=self.f.m.model_dump(mode="json")
        payload["execution_mode"]="LIVE"
        payload["runtime"].update(provider="budget-provider",model="synthetic",prompt_hash="a"*64,budget_usd="0.001")
        self.f.m=RunManifest.model_validate(payload)
        f=self.f
        with self.engine.begin() as c:
            budgets.configure(c,f.p,"budget-provider",1500,100)
            f.schedule(c);f.step(c,"VALIDATING",0)
            jobs.enqueue(c,f.actor,f.p,f.m.run_id,expected_revision=1,correlation_id="enqueue")
            self.lease=jobs.claim(c,f.m.run_id,"budget-worker")
            jobs.advance(c,self.lease,"PREPARING_ENV");jobs.advance(c,self.lease,"RUNNING")
        self.addCleanup(self.clear)
    def clear(self):
        with self.engine.begin() as c:
            tjob=t["run_jobs"]
            c.execute(tjob.update().where(tjob.c.run_id==self.lease.run_id).values(status="CANCELLED",lease_token=None,lease_until=None,worker_id=None))
    def reserve(self,c,cost=600,tokens=60,ident=None):
        return budgets.reserve(c,self.lease,"budget-provider",ident or uuid4(),cost,tokens)
    def test_database_cancellation_stops_leased_container(self):
        from concurrent.futures import ThreadPoolExecutor
        image=os.environ["TRACEFAULT_TEST_IMAGE_ID"]
        runner=Sandbox([image])
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(run_leased,self.engine,self.lease,runner,image,["/bin/sleep","20"],Limits(timeout_seconds=10))
            # Wait for actual running container, not just a cancelled preflight.
            deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                ids=subprocess.check_output(["docker","ps","-q","--filter","label=tracefault.run="+str(self.lease.run_id)],text=True).strip()
                if ids: break
                if pending.done(): pending.result()
                time.sleep(.05)
            else: self.fail("leased container never started")
            with self.engine.begin() as c:
                jobs.cancel(c,self.f.actor,self.f.p,self.lease.run_id,4)
            with self.assertRaises(SandboxCancelled): pending.result(timeout=15)
        self.assertEqual(subprocess.check_output(["docker","ps","-aq","--filter","label=tracefault.run="+str(self.lease.run_id)],text=True).strip(),"")
    def test_run_budget_and_unknown_usage(self):
        with self.engine.begin() as c:
            self.reserve(c,600,30)
            with self.assertRaises(budgets.BudgetExceeded): self.reserve(c,401,20)
            self.reserve(c,400,20)
    def test_token_cap(self):
        with self.engine.begin() as c:
            self.reserve(c,10,80)
            with self.assertRaises(budgets.BudgetExceeded): self.reserve(c,10,21)
    def test_settlement_releases_only_known_unused_reservation(self):
        with self.engine.begin() as c:
            ident=self.reserve(c)
            self.assertEqual(budgets.settle(c,self.lease,"budget-provider",ident,200,20),"SETTLED")
            self.reserve(c,800,80)
            with self.assertRaises(budgets.BudgetExceeded): self.reserve(c,0,1)
    def test_duplicate_call_and_overrun(self):
        with self.engine.begin() as c:
            ident=self.reserve(c)
            with self.assertRaises(budgets.BudgetExceeded): self.reserve(c,ident=ident)
            self.assertEqual(budgets.settle(c,self.lease,"budget-provider",ident,700,60),"OVERRUN")
            with self.assertRaises(budgets.BudgetExceeded): self.reserve(c,1,1)
    def test_cancelled_lease_denies_reservation(self):
        with self.engine.begin() as c:
            jobs.cancel(c,self.f.actor,self.f.p,self.lease.run_id,4)
            with self.assertRaises(jobs.LeaseLost): self.reserve(c)
    def test_parallel_reservations_cannot_exceed_limit(self):
        from concurrent.futures import ThreadPoolExecutor
        def attempt():
            try:
                with self.engine.begin() as c: self.reserve(c,600,10)
                return True
            except budgets.BudgetExceeded: return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=pool.submit(attempt),pool.submit(attempt)
            self.assertEqual(sum([a.result(timeout=10),b.result(timeout=10)]),1)

class ContainerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image=os.environ["TRACEFAULT_TEST_IMAGE_ID"]
        cls.runner=Sandbox([cls.image])
        print("sandbox_image_id="+cls.image,flush=True)
        print("sandbox_docker_version="+subprocess.check_output(["docker","version","--format","{{.Server.Version}}"],text=True).strip(),flush=True)
    def assert_clean(self):
        self.assertEqual(subprocess.check_output(["docker","ps","-aq","--filter","label=tracefault.sandbox=1"],text=True).strip(),"")
    def test_actual_readonly_nonroot_network_none(self):
        r=self.runner.run(self.image,["/bin/sh","-c","test $(id -u) = 65534 && ! touch /blocked && touch /tmp/allowed && test $(ls /sys/class/net | wc -l) = 1 && echo isolated"])
        self.assertEqual(r.exit_code,0,r.output)
        self.assertIn(b"isolated",r.output)
        self.assert_clean()
    def test_nonzero_exit_preserved(self):
        r=self.runner.run(self.image,["/bin/sh","-c","exit 7"])
        self.assertEqual(r.exit_code,7);self.assert_clean()
    def test_timeout_kills_container(self):
        with self.assertRaises(SandboxTimeout): self.runner.run(self.image,["/bin/sleep","20"],Limits(timeout_seconds=1))
        self.assert_clean()
    def test_cancel_kills_container(self):
        start=time.monotonic()
        with self.assertRaises(SandboxCancelled):
            self.runner.run(self.image,["/bin/sleep","20"],cancelled=lambda:time.monotonic()-start>1.5)
        self.assert_clean()
    def test_output_limit_kills_container(self):
        with self.assertRaises(SandboxOutputLimit): self.runner.run(self.image,["/bin/sh","-c","yes x"],Limits(output_bytes=1024))
        self.assert_clean()
    def test_reject_unapproved_image(self):
        with self.assertRaises(SandboxError): self.runner.run("sha256:"+"0"*64,["/bin/true"])
        self.assert_clean()
    def test_stale_container_reaper(self):
        name="tf-stale-"+uuid4().hex
        subprocess.run(["docker","create","--name",name,"--label","tracefault.sandbox=1","--label","tracefault.created=0",self.image,"sleep","20"],check=True,capture_output=True)
        try:
            subprocess.run(["docker","start",name],check=True,capture_output=True)
            self.assertEqual(reap_stale(lambda *_:True),1)
            self.assert_clean()
        finally: subprocess.run(["docker","rm","-f",name],capture_output=True)

if __name__=="__main__": unittest.main(verbosity=2)
