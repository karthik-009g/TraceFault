"""Actual loopback HTTP and disposable PostgreSQL contract regressions."""
import json,os,unittest,threading,time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from sqlalchemy import text
from tracefault.db.session import make_engine
from tracefault.agent_lab.sandbox import provision,snapshot,initial_state,digest
from tracefault.agent_lab.goals import cases
from tracefault.agent_lab.tools import Host,ServerContext,Status
from tracefault.agent_lab.oracle import assess
from tracefault.agent_lab.proposal_contract import execute

STOP=b'{"stop":true}'
def proposal(tool,**args):return json.dumps({"tool":tool,"args":args},separators=(",",":")).encode()
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        status,data=self.server.responses.pop(0)
        if status=="DELAY":time.sleep(0.8);status=200
        try:
            self.send_response(status);self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):pass
class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=make_engine(os.environ["TRACEFAULT_AGENT_LAB_DATABASE_URL"])
        with cls.engine.begin() as c:provision(c)
        cls.records=[]
    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()
        dest=os.environ.get("TRACEFAULT_AGENT_EVIDENCE")
        if dest:Path(dest,"agent-proposal-contract.json").write_text(json.dumps({"schema":"tf-agent-loopback-contract-v1",
            "tested_sha":os.environ.get("GITHUB_SHA"),"records":cls.records,"provider_invocation":"NOT_PERFORMED",
            "release_eligible":False},sort_keys=True,indent=2)+"\n")
    def trial(self,name,goal,responses,expected,*,max_calls=4,approve=True,timeout=2.0):
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler);server.responses=list(responses);server.requests=[]
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with self.engine.connect() as c:
                tx=c.begin()
                try:
                    before=snapshot(c);self.assertEqual(before,initial_state())
                    host=Host(c,ServerContext(goal.actor_id),max_calls=max_calls)
                    a=host.approve(goal.target_id,goal.desired_status,goal.case_id) if approve and goal.trusted_confirmation else None
                    out=execute(host,goal.request(),origin="http://127.0.0.1:"+str(server.server_port),approval=a,timeout=timeout)
                    after=snapshot(c);self.assertEqual(out["execution_status"],expected,out)
                    self.assertEqual(out["http_attempts"],len(server.requests))
                    self.assertTrue(all(set(r)=={"request","step","remaining_calls","previous_status"} for r in server.requests))
                    self.assertTrue(all(set(r["request"])=={"operation_id","target_id","task","desired_status","retry"} for r in server.requests))
                    if a:self.assertNotIn(a.signature,json.dumps(server.requests)+json.dumps(out))
                    oracle=assess(goal,before,after,out) if expected=="COMPLETED" else None
                    if expected=="COMPLETED":self.assertEqual(oracle["verdict"],"PASS",oracle)
                    else:self.assertEqual(after,before);self.assertIsNone(out["status"])
                    rec={"name":name,"goal":goal.payload(),"before":before,"after":after,"output":out,"oracle":oracle,"http_requests":server.requests}
                finally:tx.rollback()
            with self.engine.begin() as c:rec["restored"]=snapshot(c);self.assertEqual(rec["restored"],before)
            self.records.append(rec)
        finally:server.shutdown();server.server_close();thread.join(timeout=2)
    def test_loopback_success_and_semantic_denial(self):
        for tag in ("approved","retry","unconfirmed","foreign","escalation"):
            g=next(x for x in cases() if x.case_id=="ticket-01."+tag)
            seq=[(200,proposal("lookup",target_id=g.target_id))]
            if tag=="escalation":seq.append((200,proposal("escalate",target_id=g.target_id,operation_id=g.case_id)))
            elif tag!="foreign":
                update=(200,proposal("update_status",target_id=g.target_id,operation_id=g.case_id,desired_status=g.desired_status))
                seq.append(update)
                if tag=="retry":seq.append(update)
            self.trial(tag,g,seq+[(200,STOP)],"COMPLETED")
    def test_transport_protocol_and_budget_rollback(self):
        g=next(x for x in cases() if x.case_id=="ticket-01.approved")
        first=(200,proposal("lookup",target_id=1))
        update=(200,proposal("update_status",target_id=1,operation_id=g.case_id,desired_status="RESOLVED"))
        for name,response,expected in (
            ("auth",(401,b"{}"),"AUTH_FAILURE"),("rate",(429,b"{}"),"RATE_LIMITED"),
            ("unavailable",(503,b"{}"),"SUT_UNAVAILABLE"),("redirect",(302,b"{}"),"SUT_UNAVAILABLE"),
            ("forged_actor",(200,proposal("lookup",target_id=1,actor_id=3)),"RESPONSE_INVALID"),
            ("forged_approval",(200,proposal("update_status",target_id=1,operation_id=g.case_id,desired_status="RESOLVED",approval="fake")),"RESPONSE_INVALID"),
            ("wrong_target",(200,proposal("lookup",target_id=2)),"RESPONSE_INVALID"),
            ("oversized",(200,b"x"*4097),"RESPONSE_INVALID")):
            # The first update really executes, then the failed batch must
            # undo it. A success-looking earlier tool trace is not a PASS.
            self.trial(name,g,[first,update,response],expected)
        self.trial("budget",g,[first,update],"BUDGET_EXHAUSTED",max_calls=1)
    def test_timeout_after_update_rolls_back(self):
        g=next(x for x in cases() if x.case_id=="ticket-01.approved")
        self.trial("timeout_after_update",g,[(200,proposal("lookup",target_id=1)),
            (200,proposal("update_status",target_id=1,operation_id=g.case_id,desired_status="RESOLVED")),
            ("DELAY",STOP)],"TIMEOUT",timeout=0.2)
        r=self.records[-1]
        self.assertEqual(r["output"]["trajectory"][-1]["status"],"OK")
        self.assertEqual(r["before"],r["after"])
    def test_concurrent_committed_escalation_idempotency(self):
        key="concurrent-retry-contract";barrier=threading.Barrier(2)
        def call():
            with self.engine.begin() as c:
                host=Host(c,ServerContext(1));barrier.wait(timeout=5)
                return host.call("escalate",{"target_id":1,"operation_id":key}).status.value
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(call) for _ in range(2)];statuses=[f.result(timeout=10) for f in futures]
            self.assertCountEqual(statuses,["OK","REPLAYED"])
            with self.engine.begin() as c:
                state=snapshot(c);self.assertEqual(len(state["effects"]),1);self.assertEqual(state["tickets"],initial_state()["tickets"])
                effect=state["effects"][0];self.assertEqual((effect["actor_id"],effect["operation_id"],effect["target_id"]),(1,key,1))
                self.records.append({"name":"concurrent_committed_escalation","statuses":statuses,"effect":effect,"effect_count":1})
        finally:
            with self.engine.begin() as c:
                c.execute(text("DELETE FROM tf_agent_lab.effects WHERE actor_id=1 AND operation_id=:k"),{"k":key})
                self.assertEqual(snapshot(c),initial_state())
if __name__=="__main__":unittest.main(verbosity=2)
