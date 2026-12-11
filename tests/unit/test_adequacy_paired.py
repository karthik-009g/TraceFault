"""TF035/036 denominator, pairing and inference negative controls."""
from dataclasses import replace
import unittest

from tracefault.evaluators.adequacy import Decision as D, Truth as T, Label, Prediction, Evaluator, digest, summarize
from tracefault.evaluators.paired import compare


def label(i, truth, cluster=None, stratum="s"):
    return Label(str(i), cluster or str(i), stratum, truth, digest(["label", i]))


def evaluator(name, values):
    return Evaluator(name, digest(name), tuple(Prediction(str(i), x, digest([name,i,x])) for i,x in values.items()))


class AdequacyTests(unittest.TestCase):
    def setUp(self):
        self.labels = tuple(label(i, t) for i,t in enumerate(
            (T.BAD,T.BAD,T.HEALTHY,T.HEALTHY,T.BAD,T.HEALTHY,T.INVALID,T.INCONCLUSIVE,T.SUPPLEMENTAL,T.BAD)))
        self.e = evaluator("e", {0:D.FAIL,1:D.PASS,2:D.FAIL,3:D.PASS,4:D.ERROR,
                                  5:D.INCONCLUSIVE,6:D.FAIL,7:D.PASS,8:D.FAIL})

    def test_confusion_coverage_and_exclusion(self):
        r = summarize(self.labels,self.e)
        self.assertEqual(r["confusion"],dict(TP=1,FP=1,FN=1,TN=1))
        self.assertEqual((r["eligible"],r["assessed"],r["coverage"]),(7,4,4/7))
        self.assertEqual(r["excluded"],dict(INVALID=1,INCONCLUSIVE=1,SUPPLEMENTAL=1))
        self.assertEqual(r["eligible_unassessed"],dict(MISSING=1,ERROR=1,NOT_EVALUATED=0,INCONCLUSIVE=1))
        for x in ("recall","specificity","false_pass_rate","false_reject_rate","accuracy"):
            self.assertEqual(r[x],.5)
        self.assertEqual(r["known_bad_detection_lower_bound"],.25)

    def test_undefined_denominators(self):
        r = summarize((label(0,T.INVALID),),evaluator("e",{}))
        for k in ("recall","specificity","coverage","accuracy","false_pass_rate","false_reject_rate"):
            self.assertIsNone(r[k])
        self.assertFalse(r["release_eligible"])

    def test_duplicates_unknown_identity_and_cluster_strata(self):
        for labels,e in ((self.labels+self.labels,self.e),
                         (self.labels,evaluator("e",{99:D.FAIL})),
                         ((label(0,T.BAD,"c","a"),label(1,T.BAD,"c","b")),evaluator("e",{}))):
            with self.assertRaises(ValueError):
                summarize(labels,e)
        with self.assertRaises(ValueError):
            replace(self.e,predictions=self.e.predictions+self.e.predictions)

    def test_missing_is_not_pass(self):
        r = summarize((label(0,T.BAD),),evaluator("e",{}))
        self.assertEqual(r["eligible_unassessed"]["MISSING"],1)
        self.assertIsNone(r["recall"])
        self.assertEqual(r["known_bad_detection_lower_bound"],0)


class PairedTests(unittest.TestCase):
    def setUp(self):
        self.labels = tuple(label(i,T.BAD if i<4 else T.HEALTHY) for i in range(8))
        self.a = evaluator("a",{i:D.PASS for i in range(8)})
        self.b = evaluator("b",{i:D.FAIL if i<4 else D.PASS for i in range(8)})

    def test_paired_exact_and_reproducible_bootstrap(self):
        args=dict(seed=17,resamples=500,independent_clusters=True)
        r=compare(self.labels,self.a,self.b,**args)
        self.assertEqual(r["accuracy_difference"],.5)
        self.assertEqual(r["paired_correctness"],dict(both_correct=4,baseline_only=0,candidate_only=4,both_wrong=0))
        self.assertEqual(r["mcnemar"]["exact_two_sided_p"],.125)
        self.assertEqual(r,compare(tuple(reversed(self.labels)),self.a,self.b,**args))
        self.assertTrue(r["bootstrap"]["interval"][0]<=.5<=r["bootstrap"]["interval"][1])

    def test_unproven_independence_no_p_or_ci(self):
        r=compare(self.labels,self.a,self.b,seed=1)
        self.assertIsNone(r["mcnemar"]["exact_two_sided_p"])
        self.assertIsNone(r["bootstrap"]["interval"])
        self.assertEqual(r["accuracy_difference"],.5)

    def test_cluster_bootstrap_and_mcnemar_guard(self):
        labels=tuple(replace(x,cluster_id=str(i//2),stratum=str(i//4)) for i,x in enumerate(self.labels))
        r=compare(labels,self.a,self.b,seed=2,resamples=500,independent_clusters=True)
        self.assertEqual(r["strata"],{"0":2,"1":2})
        self.assertEqual(r["bootstrap"]["interval"],[.5,.5])
        self.assertEqual(r["mcnemar"]["status"],"WITHIN_CLUSTER_DEPENDENCE")

    def test_incomplete_pairs_and_singleton_strata(self):
        b=replace(self.b,predictions=self.b.predictions[:-1])
        r=compare(self.labels,self.a,b,seed=1,independent_clusters=True)
        self.assertEqual((r["jointly_assessed"],r["baseline_only_assessed"]),(7,1))
        self.assertEqual(r["bootstrap"]["status"],"INCOMPLETE_PAIRS")
        labels=tuple(replace(x,stratum=x.unit_id) for x in self.labels)
        r=compare(labels,self.a,self.b,seed=1,independent_clusters=True)
        self.assertEqual(r["bootstrap"]["status"],"INSUFFICIENT_CLUSTERS_PER_STRATUM")

    def test_all_abstain_and_distinct_versions(self):
        r=compare(self.labels,self.a,evaluator("none",{}),seed=1)
        self.assertIsNone(r["accuracy_difference"])
        self.assertEqual(r["jointly_assessed"],0)
        with self.assertRaises(ValueError):
            compare(self.labels,self.a,self.a,seed=1)
        with self.assertRaises(ValueError):
            compare(self.labels,self.a,self.b,seed=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
