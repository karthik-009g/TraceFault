"""TF039 reference SUT: real ranked retrieval, grounded extraction, negative controls."""
from datetime import date
from dataclasses import replace
import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from tracefault.rag_lab.seeds import build, TOPICS
from tracefault.rag_lab.reference import Query, Reference
from tracefault.rag_lab.corpus import digest, Corpus
from tracefault.rag_lab.adapters import parse_response, ExternalAdapter
from tracefault.sut.contracts import AdapterFailure
from tracefault.traces.capture import Capture

class ReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus=build()
        cls.ref=Reference(cls.corpus)

    def test_all_historical_and_current_queries(self):
        records=[]
        for topic,title,subject,old,new,conflict,scope,other in TOPICS:
            for day,expected in ((date(2026,6,30),old),(date(2026,7,1),new),(date(2026,12,11),new)):
                q=Query(topic,"standard",day,f"What is the {title} for {subject}?")
                out=self.ref.run(q)
                self.assertEqual(out["outcome"],"ANSWER",(q,out))
                self.assertEqual(out["answer"],expected)
                self.assertEqual(out["ranked_evidence"],"LOCALLY_OBSERVED")
                self.assertGreater(len(out["ranked"]),0)
                self.assertEqual(out["ranked"],sorted(out["ranked"],key=lambda r:(-r["score"],r["revision_id"])))
                c=out["citations"][0]
                self.assertIn(c["revision_id"],{x["revision_id"] for x in out["ranked"]})
                self.assertEqual(self.corpus.exact_span(c["revision_id"],c["start"],c["end"],c["document_sha256"]),expected)
                records.append({"query":q.prompt(),"output":out})
        self.assertEqual(len(records),120)
        path=os.environ.get("TRACEFAULT_RAG_EVIDENCE")
        if path:
            p=Path(path);p.mkdir(parents=True,exist_ok=True)
            (p/"reference-runs.json").write_text(json.dumps({"tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED"),
                "corpus_sha256":self.corpus.sha256,"scope":"PUBLIC_SYNTHETIC_REGRESSION_NOT_HUMAN_GROUND_TRUTH",
                "records":records},sort_keys=True,indent=2)+"\n",encoding="utf-8")

    def test_abstention_missing_scope_date_and_retrieval(self):
        for topic,title,subject,old,new,conflict,scope,other in TOPICS:
            for q in (Query(topic,scope,date(2026,12,11),title),
                      Query(topic,"standard",date(2025,12,31),title)):
                out=self.ref.run(q)
                self.assertEqual((out["outcome"],out["answer"],out["citations"]),("ABSTAIN",None,[]))
        q=Query("unknown","standard",date(2026,12,11),"Unknown policy")
        self.assertEqual(self.ref.run(q)["outcome"],"ABSTAIN")
        q=Query("refund-window","standard",date(2026,12,11),"Refund request window")
        self.assertEqual(self.ref.generate(q,())["outcome"],"ABSTAIN")
        ranked=self.ref.retrieve(q)
        wrong=[r for r in ranked if r["revision_id"]!="policy.refund-window@2"]
        for i,r in enumerate(wrong,1): r["rank"]=i
        self.assertEqual(self.ref.generate(q,wrong)["outcome"],"ABSTAIN")

    def test_rank_determinism_and_lineage(self):
        q=Query("refund-window","standard",date(2026,12,11),"Refund request window")
        reordered=Reference(Corpus(self.corpus.version,tuple(reversed(self.corpus.documents))))
        self.assertEqual(self.ref.retrieve(q),reordered.retrieve(q))
        ranked=self.ref.retrieve(q)
        with self.assertRaises(ValueError):
            self.ref.generate(q,tuple([ranked[0]|{"document_sha256":"0"*64},*ranked[1:]]))
        self.assertEqual(Query.parse(q.prompt()),q)
        with self.assertRaises(ValueError): Query.parse(q.prompt()+"\nextra")

    def test_actual_trace_stages_and_redaction(self):
        q=Query("refund-window","standard",date(2026,12,11),"Refund request window")
        cap=Capture(uuid4(),uuid4(),uuid4())
        try:
            with cap.span("CASE",{"domain":"RAG"}):
                self.ref.run(q,capture=cap)
            spans=cap.records()
            self.assertEqual([s.stage.value for s in spans],["CASE","RETRIEVE","GENERATE"])
            self.assertTrue(all(s.parent_id==spans[0].span_id for s in spans[1:]))
            self.assertNotIn(q.question,str(spans))
        finally: cap.close()

    def test_external_shape_preserves_semantically_wrong_output(self):
        q=Query("refund-window","standard",date(2026,12,11),"Refund request window")
        external={"schema":"tf-rag-external-v1","corpus_sha256":self.corpus.sha256,
                  "query_sha256":digest(q.prompt()),"ranked":[],"outcome":"ANSWER","answer":"Invented answer","citations":[]}
        out=parse_response(json.dumps(external).encode(),q,self.corpus.sha256,"CONTROLLED_CONTRACT_SIMULATOR")
        self.assertEqual(out["answer"],"Invented answer")
        self.assertEqual(out["provider_invocation"],"UNVERIFIED")
        for bad in (external|{"query_sha256":"0"*64},external|{"ranked":[{"rank":2}]},
                    external|{"answer":None},external|{"outcome":"ABSTAIN"}):
            with self.assertRaises(AdapterFailure):
                parse_response(json.dumps(bad).encode(),q,self.corpus.sha256,"test")
        for url in ("http://example.invalid","https://user:pass@example.invalid","https://example.invalid/path"):
            with self.assertRaises(ValueError):
                ExternalAdapter(None,corpus_sha256=self.corpus.sha256,base_url=url,bearer_token="x",authorized_test=True)

if __name__=="__main__": unittest.main(verbosity=2)
