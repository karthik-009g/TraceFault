"""TF040–042: public synthetic evaluation and negative evidence controls."""
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import unittest
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.reference import Reference
from tracefault.rag_lab.ground_truth import cases, review_packet, RUBRIC_SHA256
from tracefault.rag_lab.evaluation import assess, aggregate
from tracefault.rag_lab.corpus import digest

class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus=build()
        cls.ref=Reference(cls.corpus)
        cls.cases=cases(cls.corpus)

    def test_ground_truth_and_blind_packet(self):
        self.assertEqual(len(self.cases),200)
        self.assertEqual(sum(c.expected_answer is not None for c in self.cases),120)
        self.assertEqual(len({c.query.topic_id for c in self.cases}),40)
        packet=review_packet(self.corpus,self.cases)
        self.assertEqual(packet["rubric_sha256"],RUBRIC_SHA256)
        self.assertEqual(packet["review_status"],"NOT_REVIEWED")
        self.assertTrue(all(set(c)=={"case_id","prompt"} for c in packet["cases"]))
        self.assertTrue(all(not c.payload()["human_reviewed"] for c in self.cases))

    def test_actual_benchmark_and_export(self):
        records=[]
        for c in self.cases:
            output=self.ref.run(c.query)
            report=assess(self.corpus,c,output)
            self.assertEqual(report["verdict"],"PASS",(c.case_id,report))
            records.append({"label":c.payload(),"output":output,"evaluation":report})
        summary=aggregate([r["evaluation"] for r in records])
        self.assertEqual(summary["generation_pass"],200)
        self.assertEqual(summary["retrieval"]["3"]["recall"],1.)
        self.assertEqual(summary["retrieval"]["8"]["eligible"],120)
        self.assertEqual(summary["retrieval"]["8"]["excluded_no_relevant"],80)
        self.assertEqual(summary["latency_ns"]["observed"],200)
        path=os.environ.get("TRACEFAULT_RAG_EVIDENCE")
        if path:
            p=Path(path);p.mkdir(parents=True,exist_ok=True)
            payload={"schema":"tf-rag-evaluation-v1","tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED"),
                "corpus_sha256":self.corpus.sha256,"rubric_sha256":RUBRIC_SHA256,
                "labels_sha256":digest([c.payload() for c in self.cases]),
                "human_reviewed":False,"records":records,"summary":summary}
            (p/"rag-evaluation.json").write_text(json.dumps(payload,sort_keys=True,indent=2)+"\n",encoding="utf-8")
            (p/"rag-review-packet.json").write_text(json.dumps(review_packet(self.corpus,self.cases),sort_keys=True,indent=2)+"\n",encoding="utf-8")
        print("TF040-042 public synthetic evaluation:",json.dumps(summary,sort_keys=True),flush=True)

    def test_retrieval_and_generation_distinguished(self):
        c=next(c for c in self.cases if c.case_id=="refund-window.current")
        original=self.ref.run(c.query)
        removed=deepcopy(original)
        removed["ranked"]=[r for r in removed["ranked"] if r["revision_id"]!=c.relevant_revision]
        for i,r in enumerate(removed["ranked"],1):r["rank"]=i
        removed.update(outcome="ABSTAIN",answer=None,citations=[])
        r=assess(self.corpus,c,removed)
        self.assertEqual((r["verdict"],r["diagnosis"]),("FAIL","RETRIEVAL_MISS"))
        self.assertEqual(r["retrieval"]["8"]["recall"],0)
        wrong=original|{"answer":"Requests close after 99 calendar days."}
        r=assess(self.corpus,c,wrong)
        self.assertEqual((r["verdict"],r["diagnosis"]),("FAIL","GENERATION_FAILURE"))
        self.assertFalse(r["claim_exact_match"])
        self.assertEqual(r["retrieval"]["8"]["recall"],1)

    def test_stale_missing_and_forged_citations(self):
        c=next(c for c in self.cases if c.case_id=="refund-window.current")
        original=self.ref.run(c.query)
        for altered in ([],[original["citations"][0]|{"quote":"invented"}],
                        [original["citations"][0]|{"start":0}],
                        [original["citations"][0]|{"document_sha256":"0"*64}]):
            r=assess(self.corpus,c,original|{"citations":altered})
            self.assertEqual(r["verdict"],"FAIL")
            self.assertFalse(r["citation_support"])
        old=next(c for c in self.cases if c.case_id=="refund-window.historical")
        r=assess(self.corpus,c,original|{"citations":self.ref.run(old.query)["citations"],
                                       "answer":old.expected_answer})
        self.assertEqual(r["verdict"],"FAIL")
        self.assertFalse(r["citation_checks"][0]["applicable"])

    def test_false_answer_to_unanswerable_and_external_scope(self):
        c=next(c for c in self.cases if c.expected_answer is None)
        out=self.ref.run(c.query)
        self.assertIsNone(assess(self.corpus,c,out)["retrieval"]["8"]["recall"])
        r=assess(self.corpus,c,out|{"answer":"fabricated","outcome":"ANSWER"})
        self.assertEqual(r["diagnosis"],"UNSUPPORTED_ANSWER")
        reported=assess(self.corpus,c,out|{"ranked_evidence":"EXTERNAL_REPORTED_UNVERIFIED"})
        self.assertEqual(reported["diagnosis"],"RETRIEVAL_UNVERIFIED")
        self.assertIsNone(reported["retrieval_latency_ns"])
        with self.assertRaises(ValueError):aggregate([reported])

    def test_invalid_evidence_lineage_and_duplicate_denominator(self):
        c=self.cases[0];out=self.ref.run(c.query)
        for bad in (out|{"query_sha256":"0"*64},out|{"corpus_sha256":"0"*64},
                    out|{"ranked":[out["ranked"][0],out["ranked"][0]]},
                    out|{"retrieval_latency_ns":-1}):
            with self.assertRaises(ValueError):assess(self.corpus,c,bad)
        r=assess(self.corpus,c,out)
        with self.assertRaises(ValueError):aggregate([r,r])

if __name__=="__main__":unittest.main(verbosity=2)
