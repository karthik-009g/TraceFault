"""TF013: real Redis wakeups and PostgreSQL worker recovery."""
import os
import unittest
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import select,text
from redis import Redis
import test_run_lifecycle as fixtures
from tracefault.db.migrate import migrate
from tracefault.db.session import make_engine
from tracefault.db.models import tables as t
from tracefault.execution import lifecycle as lc
from tracefault.execution import jobs as q
from tracefault.core.contracts import RunManifest

class WorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        cls.engine=make_engine(cls.url)
        with cls.engine.connect() as c:
            db,server=c.execute(text("select current_database(),version()")).one()
            if db!="tracefault_test" or not server.startswith("PostgreSQL") or c.scalar(text("select version_num from alembic_version"))!="0004":
                raise RuntimeError("dedicated PostgreSQL revision 0004 required")
            print("worker_postgres_server="+server,flush=True)
        migrate(cls.url,"0005")
        cls.redis=Redis.from_url(os.environ["TRACEFAULT_TEST_REDIS_URL"],socket_timeout=2,socket_connect_timeout=2)
        assert cls.redis.ping()
        print("worker_redis_version="+cls.redis.info("server")["redis_version"],flush=True)
        with cls.engine.begin() as c: q.configure_pool(c,"reference",1)
    @classmethod
    def tearDownClass(cls):
        cls.redis.close()
        cls.engine.dispose()
    def setUp(self):
        self.f=fixtures.LifecycleTests("test_idempotent_schedule_and_conflicting_payload")
        self.f.engine=self.engine
        self.f.setUp()
        self.w=q.RedisWakeups(self.redis,"tf-test:"+uuid4().hex)
        self.addCleanup(self.redis.delete,self.w.key)
        self.addCleanup(self.release_jobs)
    def release_jobs(self):
        # Isolated disposable test rows, release pool for next test without deleting evidence.
        with self.engine.begin() as c:
            c.execute(t["run_jobs"].update().where(t["run_jobs"].c.status=="LEASED").values(status="READY",lease_token=None,lease_until=None,worker_id=None))
    def enqueue(self,f=None,attempts=3):
        f=f or self.f
        with self.engine.begin() as c:
            f.schedule(c)
            f.step(c,"VALIDATING",0)
            return q.enqueue(c,f.actor,f.p,f.m.run_id,expected_revision=1,correlation_id="queue",max_attempts=attempts)
    def claim(self,ident=None,worker="w"):
        with self.engine.begin() as c: return q.claim(c,ident or self.f.m.run_id,worker)
    def expire(self,ident=None):
        with self.engine.begin() as c:
            c.execute(t["run_jobs"].update().where(t["run_jobs"].c.run_id==(ident or self.f.m.run_id)).values(lease_until=text("clock_timestamp() - interval '1 second'")))
    def due(self,ident=None):
        with self.engine.begin() as c:
            c.execute(t["run_jobs"].update().where(t["run_jobs"].c.run_id==(ident or self.f.m.run_id)).values(available_at=text("clock_timestamp() - interval '1 second'")))
    def status(self,ident=None):
        with self.engine.connect() as c:
            return c.execute(select(t["run_jobs"]).where(t["run_jobs"].c.run_id==(ident or self.f.m.run_id))).mappings().one()
    def test_duplicate_wakeup_single_claim(self):
        ident=self.enqueue()
        self.assertTrue(self.w.publish(ident));self.assertTrue(self.w.publish(ident))
        first=self.claim(self.w.pop())
        self.assertIsNotNone(first);self.assertIsNone(self.w.pop())
        # Redelivery after pop still cannot claim the active lease.
        self.assertTrue(self.w.publish(ident));self.assertIsNone(self.claim(self.w.pop()))
    def test_enqueue_atomic_on_failure(self):
        f=self.f
        with self.engine.begin() as c:
            f.schedule(c);f.step(c,"VALIDATING",0)
            with self.assertRaises(ValueError):
                q.enqueue(c,f.actor,f.p,f.m.run_id,expected_revision=1,correlation_id="",max_attempts=3)
            self.assertIsNone(c.scalar(select(t["run_jobs"].c.run_id).where(t["run_jobs"].c.run_id==f.m.run_id)))
            self.assertEqual(c.scalar(select(t["runs"].c.status).where(t["runs"].c.id==f.m.run_id)),"VALIDATING")
    def test_expired_lease_fenced_and_recovered(self):
        ident=self.enqueue();old=self.claim()
        self.expire()
        with self.engine.begin() as c:
            with self.assertRaises(q.LeaseLost): q.heartbeat(c,old)
            self.assertGreaterEqual(q.recover_expired(c),1)
        self.due();new=self.claim(worker="replacement")
        self.assertNotEqual(old.token,new.token)
        self.assertEqual(new.attempt,2)
        with self.engine.begin() as c:
            with self.assertRaises(q.LeaseLost): q.advance(c,old,"PREPARING_ENV")
            q.heartbeat(c,new)
    def test_retry_exhaustion_is_terminal_failure(self):
        ident=self.enqueue(attempts=1);self.claim();self.expire()
        with self.engine.begin() as c: q.recover_expired(c)
        self.assertEqual(self.status()["status"],"DEAD")
        with self.engine.connect() as c: self.assertEqual(c.scalar(select(t["runs"].c.status).where(t["runs"].c.id==ident)),"FAILED_INFRA")
    def test_cancel_invalidates_worker(self):
        ident=self.enqueue();lease=self.claim()
        with self.engine.begin() as c:
            q.cancel(c,self.f.actor,self.f.p,ident,2)
            with self.assertRaises(q.LeaseLost): q.advance(c,lease,"PREPARING_ENV")
        self.assertEqual(self.status()["status"],"CANCELLED")
    def test_lost_redis_hint_reconciled(self):
        ident=self.enqueue();self.w.publish(ident);self.redis.delete(self.w.key)
        self.assertGreaterEqual(q.reconcile_delivery(self.engine,self.w,1000),1)
        found=[]
        while (item:=self.w.pop()) is not None: found.append(item)
        self.assertIn(ident,found)
    def test_redis_failure_does_not_erase_job(self):
        ident=self.enqueue()
        bad=Redis(host="127.0.0.1",port=1,socket_timeout=.1,socket_connect_timeout=.1,retry_on_timeout=False)
        try: self.assertFalse(q.RedisWakeups(bad,self.w.key).publish(ident))
        finally: bad.close()
        self.assertEqual(self.status()["status"],"READY")
        self.assertIsNotNone(self.claim())
    def test_pool_capacity_concurrent_claim(self):
        first=self.enqueue()
        other=fixtures.LifecycleTests("test_idempotent_schedule_and_conflicting_payload");other.engine=self.engine;other.setUp()
        second=self.enqueue(other)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=pool.submit(self.claim,first,"a"),pool.submit(self.claim,second,"b")
            self.assertEqual(sum(x is not None for x in (a.result(timeout=10),b.result(timeout=10))),1)
    def test_worker_handler_finishes_real_persisted_fixture(self):
        ident=self.enqueue();self.w.publish(ident)
        def handler(engine,lease):
            with engine.begin() as c:
                for target in ("PREPARING_ENV","RUNNING","ASSESSING","PERSISTING"): q.advance(c,lease,target)
                q.record(c,lease,self.f.case("a"))
                q.record(c,lease,self.f.case("b",verdict="FAIL"))
                self.assertEqual(q.finish(c,lease)["status"],"COMPLETED")
        self.assertTrue(q.Worker(self.engine,self.w,"worker",handler).once())
        self.assertEqual(self.status()["status"],"DONE")
    def test_handler_failure_retries_and_cannot_pass(self):
        ident=self.enqueue();self.w.publish(ident)
        def handler(engine,lease): raise RuntimeError("controlled")
        with self.assertRaises(RuntimeError): q.Worker(self.engine,self.w,"worker",handler).once()
        self.assertEqual(self.status()["status"],"READY")
        self.assertEqual(self.status()["last_error"],"WORKER_ERROR")
    def test_return_without_finish_not_success(self):
        ident=self.enqueue();self.w.publish(ident)
        self.assertTrue(q.Worker(self.engine,self.w,"worker",lambda *_:None).once())
        self.assertEqual(self.status()["status"],"READY")
    def test_ambiguous_live_execution_never_retried(self):
        # Synthetic LIVE-mode manifest exercises retry policy; no provider call.
        payload=self.f.m.model_dump(mode="json")
        payload["execution_mode"]="LIVE"
        self.f.m=RunManifest.model_validate(payload)
        ident=self.enqueue(attempts=3);lease=self.claim()
        with self.engine.begin() as c:
            q.advance(c,lease,"PREPARING_ENV");q.advance(c,lease,"RUNNING")
        self.expire()
        with self.engine.begin() as c: q.recover_expired(c)
        self.assertEqual(self.status()["status"],"DEAD")
        self.assertEqual(self.status()["attempt"],1)
        with self.engine.connect() as c:
            self.assertEqual(c.scalar(select(t["runs"].c.status).where(t["runs"].c.id==ident)),"FAILED_INFRA")

    def test_exhausted_lease_with_all_persisted_results_recovers_completion(self):
        ident=self.enqueue(attempts=1);lease=self.claim()
        with self.engine.begin() as c:
            for target in ("PREPARING_ENV","RUNNING","ASSESSING","PERSISTING"): q.advance(c,lease,target)
            q.record(c,lease,self.f.case("a"));q.record(c,lease,self.f.case("b",verdict="FAIL"))
        self.expire()
        with self.engine.begin() as c: q.recover_expired(c)
        self.assertEqual(self.status()["status"],"DONE")
        with self.engine.connect() as c:
            self.assertEqual(c.scalar(select(t["runs"].c.status).where(t["runs"].c.id==ident)),"COMPLETED")
        with self.engine.begin() as c:
            with self.assertRaises(q.LeaseLost): q.finish(c,lease)

    def test_failed_terminal_run_not_mislabeled_done(self):
        ident=self.enqueue()
        with self.engine.begin() as c:
            lc.finalize(c,self.f.actor,self.f.p,ident,expected_revision=2,correlation_id="failed",reason="fixture failure")
        self.assertIsNone(self.claim())
        self.assertEqual(self.status()["status"],"DEAD")

    def test_recovery_tick_republishes_missing_delivery(self):
        ident=self.enqueue()
        # Use a dedicated key and reconcile only this isolated ready job for this test.
        with self.engine.begin() as c:
            c.execute(t["run_jobs"].update().where(t["run_jobs"].c.run_id!=ident,t["run_jobs"].c.status=="READY").values(available_at=text("clock_timestamp() + interval '1 day'")))
        seen=[]
        def handler(engine,lease):
            seen.append(lease.run_id)
            with engine.begin() as c: q.fail(c,lease)
        self.assertTrue(q.Worker(self.engine,self.w,"tick",handler).tick())
        self.assertEqual(seen,[ident])

    def test_revoked_requester_fails_closed(self):
        ident=self.enqueue()
        with self.engine.begin() as c:
            c.execute(t["users"].update().where(t["users"].c.id==self.f.actor.user_id).values(active=False))
        self.assertIsNone(self.claim())
        self.assertEqual(self.status()["status"],"DEAD")

if __name__=="__main__": unittest.main(verbosity=2)
