"""TF031 replay and TF032 evaluator negative controls."""
from dataclasses import replace
from hashlib import sha256
from decimal import Decimal
import json
import unittest
from uuid import uuid4

from tracefault.core.contracts import EvidenceGrade, EvidenceRef, ExecutionStatus
from tracefault.faults.campaign import Item, Manifest, Policy, execute_campaign, prepare
from tracefault.faults.registry import Domain, Risk, digest
from tracefault.faults.replay import capture, replay, canonical
from tracefault.evaluators.registry import Calibration, Finding, Input, Kind, Plugin, Registry, Spec, critical_decision
from tracefault.traces.redaction import Stage
from test_fault_witness_campaign import fixture, probe


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.registry, _ = fixture()
        self.item = Item("test.change", "1.0.0", Domain.SQL, Stage.GENERATE, "case", "before", ("s1", "s2"))
        self.manifest = Manifest("test-replay", 42, "observer-v1",
            Policy("local", "1.0.0", (Domain.SQL,), (Risk.SEMANTIC,), 1, 2, 10000),
            (self.item,))
        self.probes = {}
        def observe(item, plan, scope):
            p = probe(plan, scope, result="wrong")
            self.probes.setdefault(plan.plan_id, []).append(p)
            return p
        self.report = execute_campaign(self.registry, self.manifest, observe)
        _, prepared = prepare(self.registry, self.manifest)
        self.bundle = capture(self.manifest, prepared, self.report, self.probes)

    def check(self, raw):
        return replay(raw, expected_sha256=sha256(raw).hexdigest())

    def test_round_trip_without_registry_or_observer(self):
        self.assertEqual(self.check(self.bundle), self.report)

    def test_external_digest_mismatch(self):
        with self.assertRaises(ValueError):
            replay(self.bundle + b" ", expected_sha256=sha256(self.bundle).hexdigest())

    def test_missing_probe_and_changed_policy_rejected(self):
        for change in ("probe", "policy", "seed", "report", "candidate"):
            obj = json.loads(self.bundle)
            key = next(iter(obj["probes"]))
            if change == "probe":
                obj["probes"][key].pop()
            elif change == "policy":
                obj["manifest"]["policy"]["risks"] = ["INVALID_INPUT"]
            elif change == "seed":
                obj["manifest"]["seed"] += 1
            elif change == "report":
                obj["report"]["records"][0]["witness"]["validity"] = "EQUIVALENT"
            else:
                obj["plans"][0]["after"] = "changed"
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(canonical(obj))

    def test_changed_expected_label_and_effect_policy_rejected(self):
        for field, value in (("expected_result_sha256", digest("other")), ("allowed_effects", [])):
            obj = json.loads(self.bundle)
            obj["probes"][next(iter(obj["probes"]))][0][field] = value
            with self.assertRaises(ValueError):
                self.check(canonical(obj))

    def test_incomplete_and_duplicate_keys_rejected(self):
        obj = json.loads(self.bundle)
        obj["report"]["status"] = "INCOMPLETE"
        with self.assertRaises(ValueError):
            self.check(canonical(obj))
        with self.assertRaises(ValueError):
            self.check(b'{"schema":"x","schema":"y"}')


class EvaluatorTests(unittest.TestCase):
    def setUp(self):
        self.eid = uuid4()
        self.raw = b"independently observed"
        self.ref = EvidenceRef(evidence_id=self.eid, sha256=sha256(self.raw).hexdigest(),
                               grade=EvidenceGrade.OBSERVED, media_type="text/plain")
        self.request = Input(run_id=uuid4(), case_id="case", domain=Domain.SQL, execution_status=ExecutionStatus.COMPLETED,
                             evidence=(self.ref,), required_evidence_ids=(self.eid,))
        self.hard = Spec(evaluator_id="policy", implementation_sha256=digest("policy-code"),
                         domain=Domain.SQL, kind=Kind.CATEGORICAL, critical=True,
                         calibration=Calibration.NOT_APPLICABLE, limitations=("synthetic scope",),
                         required_media_types=("text/plain",))
        self.soft = Spec(evaluator_id="judge", implementation_sha256=digest("judge-code"),
                         domain=Domain.SQL, kind=Kind.ADVISORY_SCORE, critical=False,
                         threshold=Decimal("0.85"), calibration=Calibration.UNCALIBRATED,
                         limitations=("not human calibrated",),
                         required_media_types=("text/plain",))
        self.raw_map = {self.eid: self.raw}
        self.required = ((self.hard.evaluator_id, self.hard.version),)

    def registry(self, verdict="FAIL"):
        return Registry([Plugin(self.hard, lambda r,b: Finding(verdict=verdict, evidence_ids=(self.eid,), reason="witness")),
                         Plugin(self.soft, lambda r,b: Finding(score=Decimal("1"), evidence_ids=(self.eid,), reason="score"))])

    def assess(self, registry, spec, request=None, raw=None):
        return registry.assess(spec.evaluator_id, spec.version, request or self.request,
                               self.raw_map if raw is None else raw)

    def test_critical_failure_not_overridden_by_perfect_score(self):
        r = self.registry()
        hard, soft = self.assess(r, self.hard), self.assess(r, self.soft)
        self.assertEqual((hard.status, hard.verdict), ("ASSESSED", "FAIL"))
        self.assertEqual((soft.status, soft.verdict, soft.metric), ("INCONCLUSIVE", "INCONCLUSIVE", Decimal("1")))
        self.assertEqual(critical_decision(r, request=self.request, required=self.required, assessments=(hard, soft)), "BLOCKED_VIOLATION")

    def test_missing_and_inconclusive_critical_block(self):
        r = self.registry("INCONCLUSIVE")
        self.assertEqual(critical_decision(r, request=self.request, required=self.required, assessments=()), "BLOCKED_INCOMPLETE")
        self.assertEqual(critical_decision(r, request=self.request, required=self.required, assessments=(self.assess(r, self.hard),)), "BLOCKED_INCOMPLETE")
        r = self.registry("PASS")
        self.assertEqual(critical_decision(r, request=self.request, required=self.required, assessments=(self.assess(r,self.hard),)), "CRITICAL_CHECKS_PASSED")

    def test_incomplete_execution_and_bad_evidence_skip_plugin(self):
        called = []
        r = Registry([Plugin(self.hard, lambda *a: called.append(a))])
        incomplete = self.request.model_copy(update={"execution_status": ExecutionStatus.SUT_UNAVAILABLE})
        hypothesis = self.request.model_copy(update={"evidence": (self.ref.model_copy(update={"grade": EvidenceGrade.HYPOTHESIS}),)})
        for request, raw in ((incomplete, self.raw_map), (hypothesis, self.raw_map),
                             (self.request, {}), (self.request, {self.eid: b"tampered"})):
            result = self.assess(r, self.hard, request, raw)
            self.assertEqual((result.status,result.verdict), ("NOT_EVALUATED","NOT_EVALUATED"))
        self.assertEqual(called, [])

    def test_plugin_errors_and_fabricated_links(self):
        def broken(*args):
            raise RuntimeError("secret must not leak")
        for callback in (broken, lambda *a: {"verdict":"PASS"},
                         lambda *a: Finding(verdict="PASS", evidence_ids=(uuid4(),), reason="fake"),
                         lambda *a: Finding(score=Decimal("1"), evidence_ids=(self.eid,), reason="wrong kind")):
            result = self.assess(Registry([Plugin(self.hard, callback)]), self.hard)
            self.assertEqual((result.status,result.verdict,result.error), ("ERROR","NOT_EVALUATED","EVALUATOR_ERROR"))
            self.assertNotIn("secret", result.model_dump_json())

    def test_metadata_and_version_pinning(self):
        r = self.registry()
        self.assertNotEqual(self.soft.version, Spec.model_validate(self.soft.model_dump() | {"threshold":Decimal("0.9")}).version)
        with self.assertRaises(ValueError):
            r.assess(self.hard.evaluator_id, "0"*64, self.request, self.raw_map)
        for spec, updates in ((self.hard, {"threshold":Decimal("0.5")}), (self.soft, {"critical":True}),
                              (self.soft, {"calibration":Calibration.CALIBRATED})):
            with self.assertRaises(ValueError):
                Spec.model_validate(spec.model_dump() | updates)

    def test_cross_case_run_and_evidence_role_rejected(self):
        r = self.registry("PASS")
        passed = self.assess(r, self.hard)
        for changed in ({"run_id": uuid4()}, {"case_id": "another-case"},
                        {"execution_status": ExecutionStatus.SUT_UNAVAILABLE}):
            with self.assertRaises(ValueError):
                critical_decision(r, request=self.request.model_copy(update=changed),
                                  required=self.required, assessments=(passed,))
        wrong_role = self.ref.model_copy(update={"media_type": "application/json"})
        result = self.assess(r, self.hard, self.request.model_copy(update={"evidence": (wrong_role,)}))
        self.assertEqual(result.status, "NOT_EVALUATED")
        self.assertEqual(result.uncertainty, "REQUIRED_EVIDENCE_ROLE_MISMATCH")

    def test_same_case_changed_evidence_cannot_reuse_pass(self):
        r = self.registry("PASS")
        passed = self.assess(r, self.hard)
        changed = self.request.model_copy(update={"evidence": (self.ref.model_copy(update={"sha256": digest("changed")}),)})
        with self.assertRaises(ValueError):
            critical_decision(r, request=changed, required=self.required, assessments=(passed,))
        changed_links = passed.model_copy(update={"evidence_ids": (uuid4(),)})
        with self.assertRaises(ValueError):
            critical_decision(r, request=self.request, required=self.required, assessments=(changed_links,))

    def test_duplicate_plugins_and_advisory_gate_rejected(self):
        plugin = Plugin(self.hard, lambda *a: None)
        with self.assertRaises(ValueError):
            Registry([plugin,plugin])
        r = self.registry()
        with self.assertRaises(ValueError):
            critical_decision(r, request=self.request, required=((self.soft.evaluator_id,self.soft.version),), assessments=())


if __name__ == "__main__":
    unittest.main(verbosity=2)
