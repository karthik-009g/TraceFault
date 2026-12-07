"""Ledger self-tests: fail closed on modified weights, mappings and evidence."""
import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location("ledger",ROOT/"scripts/verify_blueprint_ledger.py")
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.ledger=m.read(ROOT/"docs/TASK_LEDGER.json")
        self.index=m.read(ROOT/"docs/receipts/INDEX.json")

    def test_real_reviewed_receipts(self):
        ids=m.verify_receipts(ROOT,self.ledger,self.index)
        self.assertTrue(set(f"TF{i:03d}" for i in range(1,7)) <= ids)

    def test_exact_task_count(self):
        self.assertEqual(len(m.validate_ledger(self.ledger)),86)

    def test_missing_task(self):
        self.ledger["tasks"].pop()
        with self.assertRaises(ValueError): m.validate_ledger(self.ledger)

    def test_zero_weight(self):
        self.ledger["tasks"][0]["weight"]=0
        with self.assertRaises(ValueError): m.validate_ledger(self.ledger)

    def test_duplicate_task(self):
        self.ledger["tasks"][1]["id"]="TF001"
        with self.assertRaises(ValueError): m.validate_ledger(self.ledger)

    def test_missing_requirement(self):
        self.ledger["release_criteria"].pop()
        with self.assertRaises(ValueError): m.validate_ledger(self.ledger)

    def test_missing_fault_family(self):
        self.ledger["fault_families"].pop()
        with self.assertRaises(ValueError): m.validate_ledger(self.ledger)

    def test_missing_section(self):
        self.ledger["section_coverage"]["4"]=[]
        with self.assertRaises(ValueError): m.validate_ledger(self.ledger)

    def test_bad_dependency(self):
        self.ledger["tasks"][1]["depends_on"]=[]
        with self.assertRaises(ValueError): m.validate_ledger(self.ledger)

    def test_bad_blob(self):
        self.index["reviewed_receipts"][0]["blob"]="0"*40
        with self.assertRaises(ValueError): m.verify_receipts(ROOT,self.ledger,self.index)

    def test_duplicate_receipt(self):
        self.index["reviewed_receipts"].append(copy.deepcopy(self.index["reviewed_receipts"][0]))
        with self.assertRaises(ValueError): m.verify_receipts(ROOT,self.ledger,self.index)

    def test_wrong_run(self):
        self.index["reviewed_receipts"][0]["run"]+=1
        with self.assertRaises(ValueError): m.verify_receipts(ROOT,self.ledger,self.index)

    def test_unreviewed(self):
        self.index["reviewed_receipts"][0]["decision"]="PENDING"
        with self.assertRaises(ValueError): m.verify_receipts(ROOT,self.ledger,self.index)

    def test_dependency_gap(self):
        self.index["reviewed_receipts"].pop(0)
        with self.assertRaises(ValueError): m.verify_receipts(ROOT,self.ledger,self.index)

    def test_redistributed_weight_rejected_even_if_total_unchanged(self):
        self.ledger["tasks"][0]["weight"] = 2
        self.ledger["tasks"][7]["weight"] = 2
        with self.assertRaises(ValueError): m.verify_receipts(ROOT,self.ledger,self.index)

    def test_increased_denominator_rejected(self):
        self.ledger["tasks"][0]["weight"] = 2
        with self.assertRaises(ValueError): m.validate_ledger(self.ledger)

    def test_changed_criterion_rejected(self):
        self.ledger["tasks"][7]["criterion"] = "Weaker criterion"
        with self.assertRaises(ValueError): m.verify_receipts(ROOT,self.ledger,self.index)

    def test_no_premature_gate(self):
        p=m.progress(self.ledger,{f"TF{i:03d}" for i in range(1,7)})
        self.assertEqual(p["accepted_gates"],[])
        self.assertFalse(p["deployment_ready"])

    def test_weighted_not_equal_count(self):
        p=m.progress(self.ledger,{"TF001"})
        self.assertEqual(p["verified_weight"],1)
        self.assertNotEqual(p["weighted_verification_percent"],p["unweighted_verification_percent"])


if __name__=="__main__":
    unittest.main()
