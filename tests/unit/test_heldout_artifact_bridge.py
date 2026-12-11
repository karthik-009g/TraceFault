"""TF035 bridge smoke test and TF037 freeze/reveal negative controls."""
from dataclasses import replace
from hashlib import sha256
import unittest

from tracefault.datasets.contracts import DatasetDraft
from tracefault.datasets.registry import canonical_digest
from tracefault.evaluators.heldout import Freeze, commitment, reveal, leakage_check, digest
from tracefault.evaluators.sql_adequacy import derive
from tracefault.sql_lab.policy import validate
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.evaluators.adequacy import digest as metric_digest, canonical


def draft(split, key, group, prompt):
    return DatasetDraft.model_validate({"version":"v1","domain":"SQL","source":"synthetic test",
        "license":"CC0","cases":[{"case_key":key,"split":split,"group_key":group,"prompt":prompt,
        "expected_semantics":{"intent":"test"},"accepted_outputs":[1],"refusal_conditions":[],
        "source_refs":["synthetic"]}]})


class HeldoutTests(unittest.TestCase):
    def setUp(self):
        self.public=draft("DEVELOPMENT","a","g1","List products")
        self.hidden=draft("HOLDOUT","b","g2","Count payments")
        self.nonce=b"x"*32
        self.freeze=Freeze("tf-heldout-freeze-v1",canonical_digest(self.public),
            commitment(self.hidden,self.nonce),digest("eval"),digest("rubric"),digest("env"),17,"author","reviewer")

    def verify(self,**kw):
        args=dict(expected_freeze_sha256=self.freeze.sha256,public=self.public,hidden=self.hidden,
            nonce=self.nonce,evaluator_sha256=self.freeze.evaluator_sha256,
            rubric_sha256=self.freeze.rubric_sha256,environment_sha256=self.freeze.environment_sha256,seed=17)
        return reveal(self.freeze,**(args|kw))

    def test_reveal_deterministic_not_independence_proof(self):
        r=self.verify()
        self.assertEqual(r,self.verify())
        self.assertEqual(r["shared_exact_label_signatures"],1)
        self.assertFalse(r["independent_hidden_set_verified"])
        self.assertEqual(r["semantic_leakage_review"],"REQUIRED")

    def test_frozen_inputs_and_nonce(self):
        for change in (dict(seed=18),dict(nonce=b"y"*32),dict(rubric_sha256=digest("other")),
                       dict(evaluator_sha256=digest("other")),dict(environment_sha256=digest("other")),
                       dict(expected_freeze_sha256="0"*64),dict(hidden=draft("HOLDOUT","c","g3","Other"))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.verify(**change)

    def test_public_hidden_leakage(self):
        for hidden in (draft("HOLDOUT","A","g2","Other"),draft("HOLDOUT","b","G1","Other"),
                       draft("HOLDOUT","b","g2","ＬＩＳＴ  PRODUCTS"),draft("CALIBRATION","b","g2","Other")):
            with self.assertRaises(ValueError):
                leakage_check(self.public,hidden)

    def test_identity_and_nonce_contract(self):
        with self.assertRaises(ValueError):
            replace(self.freeze,reviewer_id=" AUTHOR ")
        with self.assertRaises(ValueError):
            commitment(self.hidden,b"short")


class ArtifactBridgeTests(unittest.TestCase):
    def test_actual_policy_to_metrics_smoke(self):
        sql="SELECT id FROM products"
        decisions=[validate(sql,snapshot=s) for s in SNAPSHOTS]
        self.assertTrue(all(d.allowed for d in decisions),decisions)
        hashes=[sha256(d.canonical_sql.encode()).hexdigest() for d in decisions]
        state="a"*64
        case="SQL-01-1-1"
        unit=metric_digest([case,hashes])
        control={"classification":"HEALTHY_CONTROL","control_id":unit,"case_id":case,
            "candidate_sql":sql,"candidate_sql_sha256":sha256(sql.encode()).hexdigest(),
            "executed_canonical_sql_sha256":hashes,"oracle_status":"ASSESSED","oracle_verdict":"PASS",
            "snapshots":[{"snapshot":s,"state_before_sha256":state,"state_after_sha256":state,
                           "reference_sha256":state,"observed_sha256":state} for s in SNAPSHOTS]}
        a={"schema_version":"tf027-sql-mutation-campaign-v1","snapshot_count":len(SNAPSHOTS),
           "fault_instances":[],"healthy_controls":[control],"classification_counts":{},
           "valid_fault_count":0,"healthy_control_count":1,"tested_sha":"synthetic-control"}
        raw=canonical(a)
        report=derive(raw,expected_sha256=sha256(raw).hexdigest())
        self.assertEqual([m["confusion"]["TN"] for m in report["metrics"]],[1,1])
        self.assertEqual(report["paired"]["jointly_assessed"],1)
        with self.assertRaises(ValueError):
            derive(raw+b" ",expected_sha256=sha256(raw).hexdigest())
        control["snapshots"][0]["state_after_sha256"]="b"*64
        raw=canonical(a)
        with self.assertRaises(ValueError):
            derive(raw,expected_sha256=sha256(raw).hexdigest())


if __name__=="__main__":
    unittest.main(verbosity=2)
