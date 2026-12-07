"""TF012: actual PostgreSQL lifecycle tests."""
import os
import unittest
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import select,text,func
from sqlalchemy.exc import IntegrityError
from tracefault.auth.rbac import Principal,AuthorizationError
from tracefault.core.contracts import RunManifest,CaseRecord
from tracefault.datasets.contracts import DatasetDraft
from tracefault.datasets.registry import publish,canonical_digest
from tracefault.db.models import tables as t
from tracefault.db.migrate import migrate
from tracefault.db.session import make_engine
from tracefault.execution.lifecycle import schedule,transition,record_case,finalize,LifecycleConflict

H="a"*64
NOW="2026-01-01T00:00:00Z"

class LifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        cls.engine=make_engine(cls.url)
        with cls.engine.connect() as c:
            db,server=c.execute(text("select current_database(),version()")).one()
            if db!="tracefault_test" or not server.startswith("PostgreSQL"): raise RuntimeError("dedicated PostgreSQL required")
            if c.scalar(text("select version_num from alembic_version"))!="0003": raise RuntimeError("run TF011 first")
            print("lifecycle_postgres_server="+server,flush=True)
        migrate(cls.url,"0004")

    @classmethod
    def tearDownClass(cls): cls.engine.dispose()

    def setUp(self):
        self.p,self.tenant=uuid4(),uuid4()
        self.actor=Principal(uuid4(),"operator-"+uuid4().hex)
        self.viewer=Principal(uuid4(),"viewer-"+uuid4().hex)
        self.draft=DatasetDraft.model_validate({"version":"v1","domain":"SQL","source":"synthetic","license":"CC0","cases":[
            {"case_key":key,"split":"DEVELOPMENT","group_key":key,"prompt":key,"expected_semantics":{"value":1},"accepted_outputs":[1],"refusal_conditions":[],"source_refs":["fixture"]}
            for key in ("a","b")]})
        with self.engine.begin() as c:
            c.execute(t["tenants"].insert().values(id=self.tenant,name=str(self.tenant)))
            c.execute(t["projects"].insert().values(id=self.p,name="Synthetic",slug=str(self.p)))
            c.execute(t["project_tenants"].insert().values(project_id=self.p,tenant_id=self.tenant))
            for actor,role in ((self.actor,"OPERATOR"),(self.viewer,"VIEWER")):
                c.execute(t["users"].insert().values(id=actor.user_id,subject=actor.subject))
                c.execute(t["tenant_memberships"].insert().values(tenant_id=self.tenant,user_id=actor.user_id,role="MEMBER"))
                c.execute(t["project_memberships"].insert().values(project_id=self.p,tenant_id=self.tenant,user_id=actor.user_id,role=role))
            self.dv=publish(c,self.actor,self.p,"dataset",self.draft,correlation_id="publish")
            adapter=self.add(c,"sut_adapters",adapter_key="reference",capabilities={})
            self.sut=self.add(c,"sut_versions",adapter_id=adapter,version="v1",configuration={})
            policy=self.add(c,"evaluation_policies",name="policy",policy_sha256=H,rules={})
            ev=self.add(c,"evaluators",evaluator_key="oracle",kind="ORACLE")
            self.add(c,"evaluator_versions",evaluator_id=ev,version_sha256=H,specification={})
            self.exp=self.add(c,"experiments",dataset_version_id=self.dv,policy_id=policy,name="experiment",specification={})
            self.m=RunManifest.model_validate({"run_id":str(uuid4()),"purpose":"SUT_CAPABILITY","execution_mode":"FIXTURE","project_id":str(self.p),"sut":{"adapter":"reference","version":"v1"},"evaluator_versions":{"oracle":H},"dataset":{"id":str(self.dv),"sha256":canonical_digest(self.draft),"split":"DEVELOPMENT"},"environment":{"clock_utc":NOW,"role":"reader"},"runtime":{"python_lock_hash":H,"container_digests":[],"seed":1,"budget_usd":"0"},"integrity":{"artifact_index_sha256":H,"created_at_utc":NOW}})
            self.env=self.add(c,"environment_snapshots",snapshot_sha256=H,manifest=self.m.environment.model_dump(mode="json"))

    def add(self,c,table_name,**values):
        ident=uuid4()
        c.execute(t[table_name].insert().values(id=ident,project_id=self.p,**values))
        return ident

    def schedule(self,c,**changes):
        args=dict(experiment_id=self.exp,environment_id=self.env,sut_version_id=self.sut,idempotency_key="request",correlation_id="schedule")
        args.update(changes)
        return schedule(c,self.actor,self.p,self.m,**args)

    def step(self,c,target,revision,**changes):
        args=dict(expected_revision=revision,correlation_id="transition",reason="synthetic progression")
        args.update(changes)
        return transition(c,self.actor,self.p,self.m.run_id,target,**args)

    def persist_stage(self,c):
        self.schedule(c)
        for revision,state in enumerate(("VALIDATING","QUEUED","PREPARING_ENV","RUNNING","ASSESSING","PERSISTING")):
            self.step(c,state,revision)

    def case(self,key="a",verdict="PASS",error=False,**changes):
        e=str(uuid4())
        v=dict(run_id=str(self.m.run_id),case_id=key,execution_mode="FIXTURE",execution_provenance="SYNTHETIC_FIXTURE",
            execution_status="COMPLETED",evaluation_status="ASSESSED",oracle_verdict=verdict,request_processed=True,
            original_prompt=key,expected_semantics={"value":1},accepted_outputs=[1],refusal_conditions=[],slice_tags=[],split="DEVELOPMENT",retry_count=0,
            evidence=[dict(evidence_id=e,sha256=H,grade="VERIFIED",media_type="application/json")],
            oracle_observations=[dict(evaluator_id="oracle",evaluator_version=H,status="ASSESSED",verdict=verdict,evidence_ids=[e],denominator_basis="synthetic")])
        if error:
            v.update(execution_status="TIMEOUT",evaluation_status="ERROR",oracle_verdict="NOT_EVALUATED",request_processed=False,evidence=[],oracle_observations=[],missing_evidence=[{"field":"raw_output","reason":"timeout"}])
        v.update(changes)
        return CaseRecord.model_validate(v)

    def record(self,c,*args,**kw): return record_case(c,self.actor,self.p,self.case(*args,**kw),correlation_id="case")
    def finish(self,c,revision=6): return finalize(c,self.actor,self.p,self.m.run_id,expected_revision=revision,correlation_id="final",reason="fixture complete")

    def test_idempotent_schedule_and_conflicting_payload(self):
        with self.engine.begin() as c:
            first=self.schedule(c)
            self.assertEqual(first,self.schedule(c))
            self.assertEqual(first["expected_cases"],2)
            with self.assertRaises(LifecycleConflict): self.schedule(c,experiment_id=uuid4())
            self.assertEqual(c.scalar(select(func.count()).select_from(t["run_requests"]).where(t["run_requests"].c.project_id==self.p)),1)

    def test_concurrent_schedule_same_identity(self):
        def attempt():
            with self.engine.begin() as c: return self.schedule(c)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=pool.submit(attempt),pool.submit(attempt)
            self.assertEqual(a.result(timeout=15),b.result(timeout=15))

    def test_audit_failure_rolls_back_schedule(self):
        with self.engine.begin() as c:
            with self.assertRaises(ValueError): self.schedule(c,correlation_id="")
            self.assertIsNone(c.scalar(select(t["runs"].c.id).where(t["runs"].c.id==self.m.run_id)))

    def test_stale_skip_and_terminal_override_rejected(self):
        with self.engine.begin() as c:
            self.schedule(c)
            for state in ("RUNNING","COMPLETED"):
                with self.assertRaises(LifecycleConflict): self.step(c,state,0)
            self.step(c,"VALIDATING",0)
            with self.assertRaises(LifecycleConflict): self.step(c,"QUEUED",0)
            with self.assertRaises(ValueError): self.step(c,"QUEUED",1,correlation_id="")
            self.assertEqual(self.step(c,"QUEUED",1)["revision"],2)

    def test_complete_run_includes_behavioral_fail(self):
        with self.engine.begin() as c:
            self.persist_stage(c)
            self.record(c,"a")
            self.record(c,"b",verdict="FAIL")
            self.assertEqual(self.finish(c)["status"],"COMPLETED")
            self.assertEqual(c.scalar(select(func.count()).select_from(t["case_executions"]).where(t["case_executions"].c.run_id==self.m.run_id,t["case_executions"].c.oracle_verdict=="FAIL")),1)
            with self.assertRaises(LifecycleConflict): self.step(c,"CANCELLED",7)

    def test_partial_for_timeout(self):
        with self.engine.begin() as c:
            self.persist_stage(c)
            self.record(c,"a")
            self.record(c,"b",error=True)
            self.assertEqual(self.finish(c)["status"],"PARTIAL")

    def test_partial_when_one_case_missing(self):
        with self.engine.begin() as c:
            self.persist_stage(c)
            self.record(c,"a")
            self.assertEqual(self.finish(c)["status"],"PARTIAL")

    def test_failed_infra_if_zero_assessed(self):
        with self.engine.begin() as c:
            self.persist_stage(c)
            self.record(c,"a",error=True)
            self.assertEqual(self.finish(c)["status"],"FAILED_INFRA")

    def test_cancel_and_early_failure(self):
        with self.engine.begin() as c:
            self.schedule(c)
            self.assertEqual(self.step(c,"CANCELLED",0)["status"],"CANCELLED")
            with self.assertRaises(LifecycleConflict): self.record(c)
        m=self.m.model_dump(mode="json");m["run_id"]=str(uuid4());self.m=RunManifest.model_validate(m)
        with self.engine.begin() as c:
            self.schedule(c,idempotency_key="second")
            self.assertEqual(self.finish(c,0)["status"],"FAILED_INFRA")

    def test_case_definition_and_persistence_stage(self):
        with self.engine.begin() as c:
            self.schedule(c)
            with self.assertRaises(LifecycleConflict): self.record(c)
            self.persist_stage(c)
            for changes in ({"expected_semantics":{"value":999}},{"original_prompt":"different"}):
                with self.assertRaises(LifecycleConflict): self.record(c,**changes)
            self.record(c)
            with self.assertRaises(IntegrityError): self.record(c)

    def test_direct_sql_false_completion_rejected(self):
        with self.engine.begin() as c:
            self.persist_stage(c)
            r=t["runs"]
            with self.assertRaises(IntegrityError):
                with c.begin_nested(): c.execute(r.update().where(r.c.id==self.m.run_id).values(status="COMPLETED",revision=7))
            self.assertEqual(self.finish(c)["status"],"FAILED_INFRA")

    def test_direct_sql_cannot_mutate_managed_result(self):
        with self.engine.begin() as c:
            self.persist_stage(c)
            ident=self.record(c)
            ce=t["case_executions"]
            with self.assertRaises(IntegrityError):
                with c.begin_nested(): c.execute(ce.delete().where(ce.c.id==ident))

    def test_viewer_cannot_schedule(self):
        with self.engine.begin() as c:
            with self.assertRaises(AuthorizationError):
                schedule(c,self.viewer,self.p,self.m,experiment_id=self.exp,environment_id=self.env,sut_version_id=self.sut,idempotency_key="x",correlation_id="denied")

    def test_audit_transitions_match_revisions(self):
        with self.engine.begin() as c:
            self.persist_stage(c)
            self.record(c)
            self.finish(c)
            a=t["audit_events"]
            rows=c.execute(select(a.c.details).where(a.c.project_id==self.p,a.c.action=="RUN_TRANSITION")).scalars().all()
            self.assertEqual(sorted(x["revision"] for x in rows),list(range(1,8)))

class ZLifecycleMigration(unittest.TestCase):
    def test_rollback_reupgrade_preserves_runs(self):
        url=os.environ["TRACEFAULT_TEST_DATABASE_URL"];e=make_engine(url)
        try:
            with e.connect() as c: count=c.scalar(text("select count(*) from runs"))
            self.assertGreater(count,0)
            migrate(url,"0003",downgrade=True)
            with e.connect() as c:
                self.assertEqual(c.scalar(text("select count(*) from runs")),count)
                self.assertIsNone(c.scalar(text("select to_regclass('run_requests')")))
            migrate(url,"0004")
            with e.connect() as c:
                self.assertEqual(c.scalar(text("select version_num from alembic_version")),"0004")
                self.assertEqual(c.scalar(text("select count(*) from runs")),count)
            print("lifecycle_migration_rollback_reupgrade=true",flush=True)
        finally: e.dispose()

if __name__=="__main__": unittest.main(verbosity=2)
