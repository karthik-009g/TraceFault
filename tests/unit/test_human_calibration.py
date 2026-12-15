"""Synthetic tests of TF034 machinery; not human calibration evidence."""
import json,os,unittest
from dataclasses import replace
from pathlib import Path
from tracefault.evaluators.calibration import *
class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.cases=tuple(Case("c"+str(i),"g"+str(i),"CALIBRATION" if i<4 else "HOLDOUT","prompt "+str(i),"expected","actual "+str(i)) for i in range(8))
        self.args=dict(nonce=b"x"*32,author_id="author",reviewer_ids=("r1","r2","arb"),rubric_sha256="a"*64,evaluator_sha256="b"*64)
        self.packet,self.private=prepare(self.cases,**self.args);self.pin=digest(self.private)
        reviews=[]
        for k,v in self.private["mapping"].items():
            i=int(v["case_id"][1:]);truth="BAD" if i%2==0 else "HEALTHY"
            reviews.extend(Review(k,self.private["packet_sha256"],r,truth if not(i==0 and r=="r2") else "INCONCLUSIVE","synthetic test rationale") for r in ("r1","r2"))
            if i==0:reviews.append(Review(k,self.private["packet_sha256"],"arb",truth,"synthetic adjudication"))
        self.reviews=tuple(reviews)
        self.labels=adjudicate(self.packet,self.private,self.reviews,expected_private_sha256=self.pin);self.lpin=digest(self.labels)
    def repeats(self,split):
        return tuple(Repeat(k,"b"*64,"a"*64,"r"+str(i),i,"COMPLETED",("0.1","0.2","0.3")[i] if v["truth"]=="BAD" else ("0.7","0.8","0.9")[i],digest([k,i])) for k,v in self.labels["labels"].items() if v["split"]==split for i in range(3))
    def freeze(self):
        return freeze_threshold(self.private,self.labels,self.repeats("CALIBRATION"),expected_labels_sha256=self.lpin,grid=("0.3","0.5","0.7","0.9"))
    def test_blind_packet_and_balanced_adjudication(self):
        self.assertTrue(all(set(x)=={"blind_id","prompt","expected","actual"} for x in self.packet["cases"]))
        self.assertEqual(self.labels["counts"],{"CALIBRATION":{"BAD":2,"HEALTHY":2},"HOLDOUT":{"BAD":2,"HEALTHY":2}})
        self.assertEqual((self.labels["agreement"],self.labels["disagreements"]),(7,1))
        self.assertFalse(self.labels["human_independence_verified"])
    def test_leakage_and_reviewer_rejection(self):
        for cases,args in ((self.cases[:-1]+(replace(self.cases[-1],prompt=self.cases[0].prompt),),self.args),(self.cases,self.args|{"reviewer_ids":("author","r2","arb")})):
            with self.assertRaises(ValueError):prepare(cases,**args)
        with self.assertRaises(ValueError):adjudicate(self.packet,self.private,self.reviews[:-1],expected_private_sha256=self.pin)
        with self.assertRaises(ValueError):adjudicate(self.packet,self.private,self.reviews+(self.reviews[0],),expected_private_sha256=self.pin)
    def test_frozen_threshold_and_holdout(self):
        f=self.freeze();self.assertEqual(f["threshold"],"0.7")
        r=evaluate_holdout(self.private,self.labels,f,self.repeats("HOLDOUT"),expected_freeze_sha256=digest(f),expected_labels_sha256=self.lpin)
        self.assertEqual(r["metrics"]["confusion"],dict(TP=2,FP=0,FN=0,TN=2))
        self.assertFalse(r["human_calibration_verified"])
        self.assertFalse(any(v["threshold_disagreement"] for v in r["repeat_details"].values()))
        dest=os.environ.get("TF_CALIBRATION_EVIDENCE")
        if dest:Path(dest).write_text(json.dumps({"schema":"tf-calibration-synthetic-controls-v1","tested_sha":os.environ.get("GITHUB_SHA"),"packet":self.packet,"adjudication":self.labels,"threshold":f,"holdout":r,"human_labels":"NOT_PERFORMED","scope":"SYNTHETIC_TEST_ONLY"},sort_keys=True,indent=2)+"\n")
    def test_split_drift_and_failure_abstention(self):
        f=self.freeze();reps=self.repeats("HOLDOUT")
        with self.assertRaises(ValueError):freeze_threshold(self.private,self.labels,reps,expected_labels_sha256=self.lpin,grid=("0.5",))
        with self.assertRaises(ValueError):evaluate_holdout(self.private,self.labels,f|{"threshold":"0.1"},reps,expected_freeze_sha256=digest(f),expected_labels_sha256=self.lpin)
        with self.assertRaises(ValueError):evaluate_holdout(self.private,self.labels,f,reps+(reps[0],),expected_freeze_sha256=digest(f),expected_labels_sha256=self.lpin)
        bad=(replace(reps[0],status="ERROR",value=None),)+reps[1:]
        r=evaluate_holdout(self.private,self.labels,f,bad,expected_freeze_sha256=digest(f),expected_labels_sha256=self.lpin)
        self.assertEqual(r["metrics"]["assessed"],3)
        self.assertEqual(r["metrics"]["eligible_unassessed"]["INCONCLUSIVE"],1)
if __name__=="__main__":unittest.main(verbosity=2)
