"""Actual ML perturbations, clean controls and predeclared paired comparison."""
import json,os,unittest
from pathlib import Path
from tracefault.ml_lab.data import generate
from tracefault.ml_lab.model import fit
from tracefault.ml_lab.mutations import campaign,compare_heldout,FAMILIES,QUALITY_FAMILIES

class MutationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=generate();cls.pipeline=fit(cls.data)
    def test_actual_witness_campaign(self):
        r=campaign(self.data,self.pipeline)
        self.assertEqual((r["valid_faults"],r["invalid_data_controls"],r["controls"]),(60,20,30))
        self.assertEqual((r["detected"],r["invalid_rejected"],r["control_passes"]),(60,20,30))
        self.assertEqual(r["families"],{f:4 if f in QUALITY_FAMILIES else 6 for f,_ in FAMILIES}|{"ML-CONTROL":30})
        self.assertTrue(r["source_unchanged"])
        self.assertEqual(len({x["canonical_id"] for x in r["records"] if x.get("qualifies")}),110)
        dest=os.environ.get("TRACEFAULT_ML_EVIDENCE")
        if dest:(Path(dest)/"ml-mutation-campaign.json").write_text(json.dumps(r|{"tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED")},sort_keys=True,indent=2)+"\n",encoding="utf-8")
        print("TF056 controlled ML campaign:",json.dumps({k:v for k,v in r.items() if k!="records"},sort_keys=True),flush=True)
    def test_predeclared_heldout_candidate(self):
        r=compare_heldout(self.data,self.pipeline)
        self.assertEqual(len(r["records"]),120)
        self.assertEqual(sum(r["paired_correctness"].values()),120)
        self.assertAlmostEqual(r["candidate_metrics"]["roc_auc"],1-r["baseline"]["roc_auc"])
        self.assertLess(r["roc_auc_difference"],0)
        self.assertEqual(r,compare_heldout(self.data,self.pipeline))
        dest=os.environ.get("TRACEFAULT_ML_EVIDENCE")
        if dest:(Path(dest)/"ml-paired-benchmark.json").write_text(json.dumps(r|{"tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED")},sort_keys=True,indent=2)+"\n",encoding="utf-8")
        print("TF057 paired ML benchmark:",json.dumps({"baseline_auc":r["baseline"]["roc_auc"],"candidate_auc":r["candidate_metrics"]["roc_auc"],"accuracy_difference":r["accuracy_difference"],"paired":r["paired_correctness"]},sort_keys=True),flush=True)
if __name__=="__main__":unittest.main(verbosity=2)
