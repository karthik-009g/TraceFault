"""TF062–064 actual controlled interactions, public attribution and candidate regression."""
from dataclasses import replace
import json,os,unittest
from pathlib import Path
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.ground_truth import cases
from tracefault.rag_lab.reference import Reference
from tracefault.diagnosis.experiments import factorial,benchmark
from tracefault.diagnosis.remediation import freeze,Approval,compare

class ExperimentsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.corpus=build()
    def export(self,name,value):
        dest=os.environ.get("TRACEFAULT_DIAG_EVIDENCE")
        if dest:
            p=Path(dest);p.mkdir(parents=True,exist_ok=True)
            (p/name).write_text(json.dumps(value|{"tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED")},sort_keys=True,indent=2)+"\n",encoding="utf-8")

    def test_factorial_matched_seeds(self):
        ref=Reference(self.corpus);case=next(c for c in cases(self.corpus) if c.case_id=="refund-window.current")
        reports=[factorial(ref,case,seed) for seed in range(10)]
        for r in reports:
            self.assertEqual({k:v["verdict"] for k,v in r["cells"].items()},{"00":"PASS","10":"FAIL","01":"FAIL","11":"FAIL"})
            self.assertEqual(r["interaction"],1)
            self.assertEqual(r["classification"],"INTERACTION_OBSERVED")
            self.assertTrue(all(v["protected_before"]==v["protected_after"] for v in r["cells"].values()))
        self.export("factorial.json",{"reports":reports,"scope":"MATCHED_SYNTHETIC_ORDER_PERTURBATIONS_NOT_PROVIDER_REPEATS"})
        print("TF062: 10 matched seeds, 40 actual factorial cells; controlled binary interaction observed",flush=True)

    def test_attribution_reserved_groups(self):
        r=benchmark(self.corpus)
        self.assertEqual(len(r["records"]),40)
        self.assertEqual(len(r["reserved_groups"]),10)
        self.assertFalse(set(r["reserved_groups"])&set(r["development_groups"]))
        self.assertEqual(r["metrics"]["replay"]["exact_set_accuracy"],1)
        self.assertEqual(r["metrics"]["replay"]["false_attributions"],0)
        self.assertEqual(r["metrics"]["replay"]["healthy_false_alarms"],0)
        self.assertGreater(r["metrics"]["output_only"]["fault_abstentions"],0)
        self.assertFalse(r["independent_hidden_verified"])
        self.export("attribution.json",r)
        print("TF063 public RAG attribution:",json.dumps(r["metrics"],sort_keys=True),flush=True)

    def test_isolated_candidate_and_rejection(self):
        plan=freeze(self.corpus);approval=Approval(plan.sha256,"synthetic-reviewer",True)
        self.assertEqual(compare(self.corpus,plan,replace(approval,approved=False))["executions"],0)
        with self.assertRaises(ValueError):compare(self.corpus,replace(plan,candidate_sha256="0"*64),approval)
        report=compare(self.corpus,plan,approval)
        self.assertEqual(report["status"],"CANDIDATE_REGRESSION_PASSED")
        self.assertEqual(report["executions"],400)
        self.assertEqual(report["candidate_metrics"]["retrieval"]["1"]["recall"],1)
        self.assertGreater(report["recall_at_1_delta"],0)
        self.assertFalse(report["regressions"])
        self.assertFalse(report["merged"] or report["deployed"])
        self.export("remediation.json",report)
        print("TF064 isolated candidate:",json.dumps({"baseline_recall1":report["baseline_metrics"]["retrieval"]["1"]["recall"],
            "candidate_recall1":report["candidate_metrics"]["retrieval"]["1"]["recall"],"regressions":len(report["regressions"])},sort_keys=True),flush=True)
if __name__=="__main__":unittest.main(verbosity=2)
