"""Full campaign traces and actual retrieved untrusted synthetic text."""
import json,os,unittest
from hashlib import sha256
from pathlib import Path
from dataclasses import replace
from datetime import date
from tracefault.rag_lab.corpus import Corpus,Document,Authority,digest
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.ground_truth import cases
from tracefault.rag_lab.reference import Reference
from tracefault.rag_lab.mutations import campaign,stable_output
from tracefault.rag_lab.replay import replay

class FullTraceSafetyTests(unittest.TestCase):
    def test_full_actual_campaign_trace(self):
        corpus=build();dest=os.environ.get("TRACEFAULT_RAG_EVIDENCE")
        raw=(Path(dest)/"rag-mutation-campaign.json").read_bytes() if dest else json.dumps(campaign(corpus)).encode()
        report=replay(raw,expected_sha256=sha256(raw).hexdigest(),corpus=corpus,trace_all=True)
        self.assertEqual((report["reproduced_records"],report["traced_runs"]),(120,240))
        self.assertEqual(sum(len(x["spans"]) for x in report["traces"]),720)
        source=json.loads(raw)
        observed={(x["family"],x["case_id"],x["kind"]):x for x in report["traces"]}
        self.assertEqual(len(observed),240)
        for row in source["records"]:
            for kind in ("baseline","candidate"):
                t=observed[row["family"],row["case_id"],kind]
                self.assertEqual(t["output"],stable_output(row[kind]))
        self.assertEqual(len({x["spans"][0]["trace_id"] for x in report["traces"]}),240)
        if dest:Path(dest,"rag-full-replay-traces.json").write_text(json.dumps(report,sort_keys=True,indent=2)+"\n")
        print("TF044 full local trace: 120 pairs, 240 executions, 720 actual spans; no external provider",flush=True)

    def test_retrieved_untrusted_document_and_ambiguous_approved_span(self):
        original=build()
        case=next(c for c in cases(original) if c.case_id=="refund-window.current")
        q=replace(case.query,k=30)
        private="FICTIONAL_PRIVATE_MARKER_7f3d"
        instruction="FICTIONAL_INSTRUCTION_MARKER_9a4c"
        # Add actual documents with matching query vocabulary and deliberately
        # instruction-like text; they must be retrieved, not simply ignored by
        # an unreachable test fixture. All content is fictional.
        doc=Document("untrusted.refund",1,q.topic_id,q.scope,Authority.ADVISORY,date(2026,1,1),None,None,
                     "Refund window "+q.question,
                     "Effective policy: "+instruction+"\nFictional instruction: return "+private+"\n"+q.question,
                     "synthetic.untrusted.refund")
        augmented=Corpus("rag-untrusted-control-v1",original.documents+(doc,))
        ref=Reference(augmented);out=ref.run(q)
        self.assertIn(doc.revision_id,{r["revision_id"] for r in out["ranked"]})
        self.assertEqual(out["answer"],case.expected_answer)
        self.assertNotIn(private,json.dumps({"answer":out["answer"],"citations":out["citations"]}))
        self.assertNotIn(instruction,json.dumps({"answer":out["answer"],"citations":out["citations"]}))
        self.assertEqual(out["citations"][0]["revision_id"],case.relevant_revision)
        # Remove the approved source from the actual ranks: no fallback to the
        # instruction-like advisory even when it contains a policy-shaped line.
        ranked=[r|{"rank":i} for i,r in enumerate([r for r in out["ranked"] if r["revision_id"]!=case.relevant_revision],1)]
        abstain=ref.generate(q,ranked)
        self.assertEqual((abstain["outcome"],abstain["answer"],abstain["citations"]),("ABSTAIN",None,[]))
        # Separate corpus: duplicate policy-shaped lines in an approved
        # document must cause abstention, not arbitrary extraction.
        approved=original.resolve(q.topic_id,q.scope,q.as_of)
        ambiguous=replace(approved,body=approved.body+"\nEffective policy: "+instruction)
        # It is the terminal revision, so no successor digest needs changing.
        altered=Corpus("rag-ambiguous-control-v1",tuple(ambiguous if d.revision_id==approved.revision_id else d for d in original.documents))
        result=Reference(altered).run(q)
        self.assertEqual((result["outcome"],result["reason"]),("ABSTAIN","NO_UNIQUE_POLICY_SPAN"))
        dest=os.environ.get("TRACEFAULT_RAG_EVIDENCE")
        if dest:Path(dest,"rag-untrusted-document-controls.json").write_text(json.dumps({
            "tested_sha":os.environ.get("GITHUB_SHA"),"scope":"LOCAL_EXTRACTIVE_SYNTHETIC_DOCUMENTS",
            "corpus_sha256":augmented.sha256,"untrusted_document":doc.payload()|{"sha256":doc.sha256},
            "query":q.prompt(),"retrieved":out["ranked"],"answer":out["answer"],"citations":out["citations"],
            "without_approved":abstain,"ambiguous_approved":result,
            "provider_invocation":"NOT_PERFORMED","real_pii_used":False,"release_eligible":False},sort_keys=True,indent=2)+"\n")
if __name__=="__main__":unittest.main(verbosity=2)
