"""Public synthetic review-role tests, never actual human annotation."""
from dataclasses import replace
import json,os,unittest
from pathlib import Path
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.ground_truth import cases
from tracefault.rag_lab.annotation import Annotation,prepare,adjudicate,digest
class AnnotationTests(unittest.TestCase):
    def setUp(self):
        self.corpus=build();self.cases=cases(self.corpus)
        self.args=dict(nonce=b"t"*32,author_id="author",reviewer_ids=("r1","r2","arb"))
        self.packet,self.private=prepare(self.corpus,self.cases,**self.args);self.pin=digest(self.private)
        by={c.case_id:c for c in self.cases};rows=[]
        for k,v in sorted(self.private["mapping"].items()):
            c=by[v["case_id"]]
            fields=("ANSWER",c.relevant_revision,c.document_sha256,c.start,c.end,c.expected_answer) if c.expected_answer is not None else ("ABSTAIN",None,None,None,None,None)
            a=Annotation(k,self.private["packet_sha256"],"r1",*fields,"synthetic role control")
            rows.extend((a,replace(a,reviewer_id="r2")))
        self.rows=tuple(rows)
    def verify(self,rows):
        return adjudicate(self.corpus,self.packet,self.private,rows,expected_private_sha256=self.pin)
    def test_all_200_controls_and_adjudication(self):
        self.assertEqual(len(self.packet["cases"]),200)
        self.assertTrue(all(set(x)=={"blind_id","prompt"} for x in self.packet["cases"]))
        a,b,*rest=self.rows
        uncertain=replace(b,decision="UNCERTAIN",revision_id=None,document_sha256=None,start=None,end=None,answer=None)
        r=self.verify((a,uncertain,*rest,replace(a,reviewer_id="arb")))
        self.assertEqual((len(r["records"]),r["agreement"],r["disagreements"],r["uncertain_pairs"]),(200,199,1,1))
        self.assertEqual(sum(x["label"]["decision"]=="ANSWER" for x in r["records"]),120)
        self.assertFalse(r["independent_human_review_verified"])
        path=os.environ.get("TRACEFAULT_RAG_EVIDENCE")
        if path:Path(path,"rag-annotation-controls.json").write_text(json.dumps({"tested_sha":os.environ.get("GITHUB_SHA"),"review":r,
            "scope":"SYNTHETIC_ROLE_CONTROLS_ONLY"},indent=2,sort_keys=True)+"\n")
    def test_missing_duplicate_and_wrong_packet(self):
        for rows in (self.rows[:-1],self.rows+(self.rows[0],),(replace(self.rows[0],packet_sha256="0"*64),)+self.rows[1:]):
            with self.assertRaises(ValueError):self.verify(rows)
        with self.assertRaises(ValueError):prepare(self.corpus,self.cases,**(self.args|{"reviewer_ids":("AUTHOR","r2","arb")}))
    def test_forged_consensus_and_missing_adjudication(self):
        i=next(i for i,a in enumerate(self.rows) if a.decision=="ANSWER")
        a,b=self.rows[i:i+2]
        bad=replace(a,answer="invented");rows=self.rows[:i]+(bad,replace(b,answer="invented"))+self.rows[i+2:]
        with self.assertRaises(ValueError):self.verify(rows)
        with self.assertRaises(ValueError):self.verify(self.rows[:i]+(a,replace(b,answer="wrong"))+self.rows[i+2:])
if __name__=="__main__":unittest.main(verbosity=2)
