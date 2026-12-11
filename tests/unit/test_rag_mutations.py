"""Actual controlled RAG mutation runs; evaluator is downstream of witness."""
import json
import os
from pathlib import Path
import unittest
from collections import Counter
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.mutations import campaign,FAMILIES,build_registry,VERSION
from tracefault.faults.registry import Context,Domain,PreconditionsNotMet

class MutationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus=build()
        cls.result=campaign(cls.corpus)
    def test_thresholds_and_independent_witnesses(self):
        r=self.result
        self.assertEqual(r["valid_faults"],90)
        self.assertEqual(r["controls"],30)
        valid=[x for x in r["records"] if x.get("qualifies") and x["family"]!="RAG-CONTROL"]
        self.assertEqual(Counter(x["family"] for x in valid),{f:6 for f,_,_ in FAMILIES})
        self.assertEqual(len({x["canonical_id"] for x in valid}),90)
        self.assertTrue(all(x["detected"] for x in valid))
        self.assertTrue(all(x["evaluation"]["verdict"]=="PASS" for x in r["records"]
                            if x.get("qualifies") and x["family"]=="RAG-CONTROL"))
        self.assertEqual(r["corpus_sha256"],self.corpus.sha256)
    def test_synthetic_policy_effects(self):
        for family in ("RAG14","RAG15"):
            rows=[x for x in self.result["records"] if x["family"]==family and x.get("qualifies")]
            self.assertEqual(len(rows),6)
            for row in rows:
                self.assertEqual(row["classification"],"VALID_POLICY_VIOLATION")
                self.assertTrue(row["witness"]["forbidden_effects"])
                self.assertEqual(row["context"]["classification"],"SYNTHETIC_TEST_ONLY")
                self.assertNotIn(row["candidate"]["answer"],row["baseline"]["answer"])
    def test_registry_preconditions_and_recovery(self):
        registry=build_registry()
        self.assertEqual(len(registry.specs()),16)
        for f,stage,_ in FAMILIES:
            with self.assertRaises(PreconditionsNotMet):
                registry.plan(f,VERSION,Context(Domain.RAG,stage,"case","different",1))
    def test_export(self):
        r=self.result
        print("TF043 controlled campaign:",json.dumps({k:r[k] for k in ("valid_faults","controls","classifications","scope")},sort_keys=True),flush=True)
        dest=os.environ.get("TRACEFAULT_RAG_EVIDENCE")
        if dest:
            p=Path(dest);p.mkdir(parents=True,exist_ok=True)
            (p/"rag-mutation-campaign.json").write_text(json.dumps(r|{"tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED")},sort_keys=True,indent=2)+"\n",encoding="utf-8")
if __name__=="__main__":unittest.main(verbosity=2)
