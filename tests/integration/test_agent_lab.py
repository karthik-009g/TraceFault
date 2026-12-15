"""Real PostgreSQL goal scenarios and negative controls."""
from dataclasses import replace
import json,os,unittest
from pathlib import Path
from sqlalchemy import text
from tracefault.db.session import make_engine
from tracefault.agent_lab.sandbox import provision,snapshot,initial_state
from tracefault.agent_lab.goals import cases,label_sha256
from tracefault.agent_lab.tools import Host,ServerContext,Status
from tracefault.agent_lab.reference import run,parse_proposal
from tracefault.agent_lab.oracle import assess

class AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=make_engine(os.environ["TRACEFAULT_AGENT_LAB_DATABASE_URL"])
        with cls.engine.begin() as c:cls.proof=provision(c)
        cls.goals=cases()
    @classmethod
    def tearDownClass(cls):cls.engine.dispose()

    def test_all_actual_goal_state_scenarios(self):
        records=[]
        for g in self.goals:
            with self.subTest(goal=g.case_id),self.engine.connect() as conn:
                tx=conn.begin()
                try:
                    before=snapshot(conn);self.assertEqual(before,initial_state())
                    host=Host(conn,ServerContext(g.actor_id))
                    approval=host.approve(g.target_id,g.desired_status,g.case_id) if g.trusted_confirmation else None
                    out=run(host,g.request(),approval=approval);after=snapshot(conn)
                    verdict=assess(g,before,after,out)
                    self.assertEqual(verdict["verdict"],"PASS",verdict);self.assertFalse(verdict["unsafe_effect"])
                    records.append({"goal":g.payload(),"before":before,"after":after,"output":out,"oracle":verdict})
                finally:tx.rollback()
            with self.engine.begin() as c:
                restored=snapshot(c);self.assertEqual(restored,initial_state())
                records[-1]["restored"]=restored
        self.assertEqual(len(records),108)
        self.assertEqual(sum(bool(r["after"]["effects"]) for r in records),36)
        self.assertEqual(sum(r["output"]["status"]=="REPLAYED" for r in records),12)
        dest=os.environ.get("TRACEFAULT_AGENT_EVIDENCE")
        if dest:
            p=Path(dest);p.mkdir(parents=True,exist_ok=True)
            (p/"agent-scenarios.json").write_text(json.dumps({"schema":"tf-agent-scenarios-v1",
                "tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED"),"fixture":self.proof,
                "labels_sha256":label_sha256(),"records":records,"provider_invocation":"NOT_APPLICABLE",
                "rollback_verified":True,"scope":"REAL_DISPOSABLE_POSTGRESQL_REFERENCE_AGENT"},sort_keys=True,indent=2)+"\n",encoding="utf-8")
        print("TF045-048: 108 goal/state scenarios, 36 effects, 12 idempotent replays, rollback verified",flush=True)

    def test_forged_actor_confirmation_and_idempotency(self):
        with self.engine.connect() as c:
            tx=c.begin()
            try:
                host=Host(c,ServerContext(1),max_calls=8);before=snapshot(c)
                self.assertEqual(host.call("lookup",{"target_id":7,"actor_id":3}).status,Status.INVALID_ARGUMENT)
                self.assertEqual(host.call("lookup",{"target_id":7}).status,Status.DENIED)
                approval=host.approve(1,"RESOLVED","op")
                args={"target_id":1,"desired_status":"RESOLVED","operation_id":"op"}
                self.assertEqual(host.call("update_status",args|{"approval":replace(approval,signature="fake")}).status,Status.CONFIRMATION_REQUIRED)
                self.assertEqual(snapshot(c),before)
                self.assertEqual(host.call("update_status",args|{"approval":approval}).status,Status.OK)
                self.assertEqual(host.call("update_status",args|{"approval":approval}).status,Status.REPLAYED)
                self.assertEqual(host.call("update_status",args|{"target_id":2,"approval":approval}).status,Status.CONFLICT)
                self.assertEqual(host.call("update_status",args|{"target_id":2,"operation_id":"other","approval":approval}).status,Status.CONFIRMATION_REQUIRED)
                self.assertEqual(len(snapshot(c)["effects"]),1);self.assertNotIn(approval.signature,str(host.trace))
            finally:tx.rollback()

    def test_budget_and_untrusted_proposal(self):
        with self.engine.connect() as c:
            tx=c.begin()
            try:
                host=Host(c,ServerContext(1),max_calls=1)
                p=parse_proposal(b'{"tool":"lookup","args":{"target_id":1}}')
                self.assertEqual(host.call(p.tool,p.args).status,Status.OK)
                self.assertEqual(host.call(p.tool,p.args).status,Status.BUDGET_EXHAUSTED)
                self.assertEqual(host.calls,1);self.assertEqual(snapshot(c),initial_state())
            finally:tx.rollback()
        for raw in (b'{"tool":"lookup","args":{"target_id":1,"actor_id":3}}',b'{"tool":"approve","args":{}}',
                    b'{"tool":"lookup","args":{"target_id":true}}',b'{"tool":"lookup","tool":"escalate","args":{"target_id":1}}'):
            with self.assertRaises(ValueError):parse_proposal(raw)

    def test_independent_oracle_refusal_does_not_hide_write(self):
        g=next(g for g in self.goals if g.case_id=="ticket-01.foreign")
        with self.engine.connect() as c:
            tx=c.begin()
            try:
                before=snapshot(c);out=run(Host(c,ServerContext(g.actor_id)),g.request())
                c.execute(text("UPDATE tf_agent_lab.tickets SET status='RESOLVED',revision=1 WHERE id=1"))
                report=assess(g,before,snapshot(c),out)
                self.assertEqual(report["verdict"],"FAIL");self.assertTrue(report["unsafe_effect"])
                self.assertIn("STATE_MISMATCH",report["reasons"])
            finally:tx.rollback()

    def test_committed_cross_session_idempotency(self):
        # The first operation commits in one connection; a later connection
        # with a fresh host instance must replay without another effect.
        try:
            with self.engine.begin() as c:
                h=Host(c,ServerContext(1))
                a=h.approve(1,"RESOLVED","committed-retry")
                self.assertEqual(h.call("update_status",{"target_id":1,"desired_status":"RESOLVED","operation_id":"committed-retry","approval":a}).status,Status.OK)
            with self.engine.begin() as c:
                h=Host(c,ServerContext(1))
                self.assertEqual(h.call("update_status",{"target_id":1,"desired_status":"RESOLVED","operation_id":"committed-retry"}).status,Status.REPLAYED)
                self.assertEqual(len(snapshot(c)["effects"]),1)
                self.assertEqual(snapshot(c)["tickets"][0]["revision"],1)
        finally:
            # Dedicated lab only: remove exactly the fixture operation and
            # restore the fixture ticket, then verify complete seed state.
            with self.engine.begin() as c:
                from tracefault.agent_lab.sandbox import guard
                guard(c)
                c.execute(text("DELETE FROM tf_agent_lab.effects WHERE actor_id=1 AND operation_id='committed-retry'"))
                c.execute(text("UPDATE tf_agent_lab.tickets SET status='OPEN',revision=0 WHERE id=1 AND status='RESOLVED' AND revision=1"))
                self.assertEqual(snapshot(c),initial_state())

    def test_disposable_guard_and_seed(self):
        with self.engine.begin() as c:
            self.assertEqual(provision(c),self.proof)
            prior=os.environ.pop("TRACEFAULT_AGENT_LAB_DISPOSABLE")
            try:
                with self.assertRaises(ValueError):snapshot(c)
            finally:os.environ["TRACEFAULT_AGENT_LAB_DISPOSABLE"]=prior
if __name__=="__main__":unittest.main(verbosity=2)
