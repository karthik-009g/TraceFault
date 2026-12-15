"""Public synthetic RAG exercise for the held-out receipt controls."""
from dataclasses import replace
from datetime import date
from hashlib import sha256
import json,os,unittest
from pathlib import Path
from tracefault.datasets.contracts import DatasetDraft
from tracefault.datasets.registry import canonical_digest
from tracefault.evaluators.heldout import Freeze,commitment,digest,canonical
from tracefault.evaluators.heldout_execution import plan,verify
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.reference import Reference,Query

def draft(cases):
    return DatasetDraft.model_validate({"version":"test-v1","domain":"RAG","source":"public synthetic controls","license":"CC0","cases":cases})
def row(key,split,topic,k,answer):
    q=Query(topic,"standard",date(2026,12,11),"Current approved policy",k)
    return {"case_key":key,"split":split,"group_key":topic,"prompt":q.prompt(),
            "expected_semantics":{"profile":"exact extracted answer"},"accepted_outputs":[answer],
            "refusal_conditions":[],"source_refs":["synthetic.fixture"]}
class HeldoutExecutionTests(unittest.TestCase):
    def setUp(self):
        corpus=build();self.ref=Reference(corpus)
        # For refund-window the lexical top-1 is advisory and the approved
        # document is in top-8; the actual reference abstains at k=1.
        from tracefault.rag_lab.seeds import TOPICS
        topic=next(x for x in TOPICS if x[0]=="refund-window")
        other=next(x for x in TOPICS if x[0]!="refund-window")
        self.public=draft([row("dev","DEVELOPMENT","unseen-dev-topic",8,"unused")])
        self.hidden=draft([row("healthy","HOLDOUT",other[0],8,other[4]),
                           row("bad","ADVERSARIAL",topic[0],1,topic[4])])
        self.nonce=b"s"*32
        self.freeze=Freeze("tf-heldout-freeze-v1",canonical_digest(self.public),commitment(self.hidden,self.nonce),
                           digest("evaluator"),digest("rubric"),corpus.sha256,17,"author","reviewer")
        self.kw=dict(expected_freeze_sha256=self.freeze.sha256,public=self.public,hidden=self.hidden,nonce=self.nonce,
                     evaluator_sha256=self.freeze.evaluator_sha256,rubric_sha256=self.freeze.rubric_sha256,
                     environment_sha256=self.freeze.environment_sha256,seed=17,controls={"healthy":"HEALTHY","bad":"KNOWN_BAD"})
        self.plan=plan(self.freeze,**self.kw);self.pin=digest(self.plan);self.receipts={}
        for p in self.plan["cases"]:
            c=next(x for x in self.hidden.cases if x.case_key==p["case_id"])
            output=self.ref.run(Query.parse(c.prompt))
            data=canonical({"execution_id":p["execution_id"],"case_sha256":p["case_sha256"],"plan_sha256":self.pin,
                            "status":"COMPLETED","output":output["answer"]})
            self.receipts[p["execution_id"]]=(data,sha256(data).hexdigest())
    def test_actual_controls_and_deterministic_order(self):
        self.assertEqual(self.plan,plan(self.freeze,**self.kw))
        reversed_hidden=draft([c.model_dump(mode="json") for c in reversed(self.hidden.cases)])
        self.assertEqual(self.plan,plan(self.freeze,**(self.kw|{"hidden":reversed_hidden})))
        r=verify(self.plan,self.hidden,self.receipts,expected_plan_sha256=self.pin)
        self.assertTrue(r["all_controls_witnessed"],r)
        self.assertFalse(r["independent_hidden_set_verified"])
        self.assertEqual({x["case_id"]:x["verdict"] for x in r["records"]},{"healthy":"PASS","bad":"FAIL"})
        if os.environ.get("TRACEFAULT_HELDOUT_EVIDENCE"):
            Path(os.environ["TRACEFAULT_HELDOUT_EVIDENCE"]).write_text(json.dumps({
                "tested_sha":os.environ.get("GITHUB_SHA"),"plan":self.plan,"review":r,
                "scope":"PUBLIC_SYNTHETIC_RAG_CONTROLS_NOT_INDEPENDENT_HIDDEN_SET"},indent=2,sort_keys=True)+"\n")
    def test_pins_and_missing_receipts(self):
        with self.assertRaises(ValueError):verify(self.plan,self.hidden,{},expected_plan_sha256=self.pin)
        with self.assertRaises(ValueError):verify(self.plan,self.hidden,self.receipts,expected_plan_sha256="0"*64)
        k=next(iter(self.receipts));raw,pin=self.receipts[k]
        with self.assertRaises(ValueError):verify(self.plan,self.hidden,self.receipts|{k:(raw+b" ",pin)},expected_plan_sha256=self.pin)
        with self.assertRaises(ValueError):plan(self.freeze,**(self.kw|{"seed":18}))
    def test_unavailable_does_not_witness_known_bad(self):
        k=next(x["execution_id"] for x in self.plan["cases"] if x["control"]=="KNOWN_BAD")
        raw,pin=self.receipts[k];data=canonical(json.loads(raw)|{"status":"UNAVAILABLE","output":None})
        r=verify(self.plan,self.hidden,self.receipts|{k:(data,sha256(data).hexdigest())},expected_plan_sha256=self.pin)
        self.assertFalse(r["all_controls_witnessed"])
        self.assertEqual(next(x for x in r["records"] if x["case_id"]=="bad")["verdict"],"NOT_EVALUATED")
if __name__=="__main__":unittest.main(verbosity=2)
