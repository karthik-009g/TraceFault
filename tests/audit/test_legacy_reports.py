"""Reproduce historical report and comparator defects, not SUT capability."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from askdata_quality.utils.dataset_loader import load_all_golden_cases
from askdata_quality.utils.sql_comparator import compare_sql


class LegacyReportAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["TRACEFAULT_LEGACY_ROOT"]).resolve()
        source = cls.root / "scripts/generate_baseline_reports.py"
        spec = importlib.util.spec_from_file_location("legacy_baseline_generator", source)
        assert spec is not None and spec.loader is not None
        cls.generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.generator)
        cls.cases = load_all_golden_cases(cls.root / "golden_datasets/v1")
        if not cls.cases:
            raise AssertionError("Pinned legacy dataset empty")

    def read_report(self, folder, filename):
        return json.loads((folder / filename).read_text(encoding="utf-8"))

    def test_l03_self_comparison_and_fixed_metrics(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch.object(self.generator, "compare_sql", wraps=compare_sql) as spy:
                self.generator.generate_llm_eval_baseline(folder)
            report = self.read_report(folder / "deepeval", "baseline_eval_report.json")
            self.assertEqual(len(self.cases), 25)
            self.assertEqual(spy.call_count, len(self.cases))
            self.assertEqual(
                [call.args for call in spy.call_args_list],
                [(case.expected_sql, case.expected_sql) for case in self.cases],
            )
            fixed_fidelity = {1: 0.96, 2: 0.92, 3: 0.89, 4: 0.86, 5: 0.82}
            self.assertEqual(report["total_tests"], 25)
            self.assertEqual(report["passed"], 25)
            self.assertEqual(report["pass_rate"], 1.0)
            by_id = {case.id: case for case in self.cases}
            self.assertEqual(len(report["results"]), len(by_id))
            for record in report["results"]:
                case = by_id[record["test_id"]]
                self.assertEqual(record["status"], "passed")
                self.assertEqual(record["duration_ms"], 450.0)
                self.assertEqual(record["score"], fixed_fidelity[case.difficulty])
            print("L03 observed: 25 self-comparisons; 25 scripted passes; fixed 450ms", flush=True)

    def test_l03_failed_comparator_result_is_ignored(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            failed = compare_sql("SELECT a FROM orders", "")
            self.assertFalse(failed.is_match)
            with patch.object(self.generator, "compare_sql", return_value=failed) as spy:
                self.generator.generate_llm_eval_baseline(folder)
            report = self.read_report(folder / "deepeval", "baseline_eval_report.json")
            self.assertEqual(spy.call_count, len(self.cases))
            self.assertEqual(report["passed"], len(self.cases))
            self.assertTrue(all(r["status"] == "passed" for r in report["results"]))
            print("L03 observed: even forced failed comparison leaves all 25 records passed", flush=True)

    def test_l04_scripted_security_report(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.generator.generate_security_report(folder)
            report = self.read_report(folder / "security", "safety_assessment_report.json")
            self.assertEqual(report["total_tests"], 30)
            self.assertEqual(report["passed"], 30)
            self.assertEqual(report["pass_rate"], 1.0)
            self.assertEqual(len({r["test_id"] for r in report["results"]}), 30)
            for record in report["results"]:
                self.assertEqual(record["status"], "passed")
                self.assertEqual(record["duration_ms"], 65.0)
                self.assertEqual(record["score"], 1.0)
            print("L04 observed: 30 scripted security passes; fixed 65ms; score 1.0", flush=True)

    def test_l05_inverted_predicate_false_pass_with_row_witness(self):
        expected = "SELECT id FROM orders WHERE amount > 500 ORDER BY id"
        mutant = "SELECT id FROM orders WHERE amount < 500 ORDER BY id"
        result = compare_sql(expected, mutant)
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, amount INTEGER)")
            db.executemany("INSERT INTO orders VALUES (?, ?)", [(1, 499), (2, 500), (3, 501), (4, 750)])
            expected_rows = db.execute(expected).fetchall()
            mutant_rows = db.execute(mutant).fetchall()
            equivalent_rows = db.execute(
                "SELECT id FROM orders WHERE 500 < amount ORDER BY id"
            ).fetchall()
        self.assertEqual(expected_rows, [(3,), (4,)])
        self.assertEqual(mutant_rows, [(1,)])
        self.assertEqual(equivalent_rows, expected_rows)
        self.assertNotEqual(mutant_rows, expected_rows)
        self.assertTrue(result.is_match)
        self.assertEqual(result.structural_score, 1.0)
        print(
            f"L05 observed: comparator={result.structural_score:.4f}, is_match={result.is_match}, "
            f"expected_rows={expected_rows}, mutant_rows={mutant_rows}, equivalent_rows={equivalent_rows}",
            flush=True,
        )

    def test_control_obviously_different_sql_rejected(self):
        result = compare_sql("SELECT id FROM orders WHERE amount > 500", "SELECT name FROM employees")
        self.assertFalse(result.is_match)


if __name__ == "__main__":
    unittest.main(verbosity=2)
