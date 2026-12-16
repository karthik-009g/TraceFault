"""TF058–060 trace/approval lineage negatives using synthetic records."""
import unittest,json
from dataclasses import replace
from tracefault.diagnosis.replay import *

class ReplayGuards(unittest.TestCase):
    def setUp(self):
        self.s=Snapshot(Domain.RAG,"case",digest("input"),1,"2026-12-16",tuple(sorted((k,digest(k)) for k in ASSETS[Domain.RAG])))
        self.a=Artifact.create(Stage.RAG_RETRIEVAL,["bad"])
        self.b=Artifact.create(Stage.RAG_RETRIEVAL,["good"])
        self.protected=dict(self.s.assets)["corpus"]
        self.root={"trace_id":"1"*32,"span_id":"1"*16,"parent_id":None,"stage":"CASE","start_ns":1,"end_ns":10,"status":"OK","attributes":{"domain":"RAG"},"missing_evidence":[],"evidence_ids":[]}
        self.child=self.root|{"span_id":"2"*16,"parent_id":"1"*16,"stage":"RETRIEVE","start_ns":2,"end_ns":9}
        self.spans=[self.root,self.child]
        self.calls=[]
    def run_for(self,s,a):
        self.calls.append(a.sha256)
        return Run(s.sha256,a.sha256,"FAIL" if a==self.a else "PASS",digest(a.value),self.protected,self.protected,canonical({"output":a.value}),canonical(self.spans))
    def inv(self,fn=None,**kw):
        return Investigator((Registration("registered",Domain.RAG,Stage.RAG_RETRIEVAL,(self.a.sha256,self.b.sha256),lambda:self.s,fn or self.run_for),),**kw)
    def hyp(self,r):
        return Hypothesis("h","registered","Author",Domain.RAG,Stage.RAG_RETRIEVAL,self.s.sha256,r.sha256,self.a.sha256,self.b.sha256,"PASS","One substitution","Controlled only")
    def test_trace_integrity(self):
        self.assertEqual(validate_trace(self.spans),self.root)
        for spans in ([self.child],[self.root,self.child|{"parent_id":"f"*16}],
            [self.root,self.child|{"trace_id":"2"*32}],[self.root,self.child|{"end_ns":11}],
            [self.root,self.child|{"parent_id":self.child["span_id"]}],
            [self.root,self.child|{"span_id":self.root["span_id"]}],
            [self.root,self.child|{"stage":"CASE"}],[self.root,self.child|{"status":"UNSET"}]):
            with self.subTest(spans=spans),self.assertRaises(ValueError):validate_trace(spans)
        self.spans=[self.root,self.child|{"status":"ERROR"}]
        with self.assertRaises(ValueError):self.run_for(self.s,self.a)
    def test_review_and_budget_do_not_execute(self):
        inv=self.inv(max_replays=1);base=inv.observe("registered",self.s,self.a);h=self.hyp(base)
        self.calls.clear()
        for reviewer in ("Author","AUTHOR","author"):
            with self.assertRaises(ValueError):inv.investigate(h,Review(reviewer,h.sha256,True),self.s,base,self.a,self.b)
        self.assertEqual(inv.investigate(h,Review("reviewer",h.sha256,False),self.s,base,self.a,self.b)["classification"],"REVIEWER_REJECTED")
        self.assertEqual(inv.investigate(h,Review("reviewer",h.sha256,True),self.s,base,self.a,self.b)["reason"],"REPLAY_BUDGET")
        self.assertEqual(self.calls,[])
        with self.assertRaises(ValueError):replace(h,stage="RAG_RETRIEVAL")
    def test_state_and_domain_binding(self):
        def wrong(s,a):return replace(self.run_for(s,a),protected_before_sha256=digest("wrong"),protected_restored_sha256=digest("wrong"))
        with self.assertRaisesRegex(ValueError,"protected state"):self.inv(wrong).observe("registered",self.s,self.a)
        self.spans=[self.root|{"attributes":{"domain":"SQL"}},self.child]
        with self.assertRaisesRegex(ValueError,"trace domain"):self.inv().observe("registered",self.s,self.a)
    def test_drift_stops_before_replacement(self):
        inv=self.inv();base=inv.observe("registered",self.s,self.a);h=self.hyp(base)
        def drift(s,a):
            r=self.run_for(s,a)
            return replace(r,output_sha256=digest("changed"),evidence_json=canonical({"output":"changed"}))
        self.calls.clear()
        r=self.inv(drift).investigate(h,Review("reviewer",h.sha256,True),self.s,base,self.a,self.b)
        self.assertEqual((r["classification"],r["reason"],r["replays"]),("INCONCLUSIVE","BASELINE_REPRODUCTION_DRIFT",1))
        self.assertEqual(self.calls,[self.a.sha256])
if __name__=="__main__":unittest.main(verbosity=2)
