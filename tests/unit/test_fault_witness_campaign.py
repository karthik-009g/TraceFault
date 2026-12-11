"""TF030 and TF031 decision boundaries, lineage, budgets and negative controls."""
from dataclasses import replace
import unittest

from tracefault.core.contracts import MutationValidity as V
from tracefault.faults.registry import (
    Choice, Context, Domain, Operator, OperatorSpec, Recovery, Registry, Risk, digest,
)
from tracefault.faults.witness import Basis, Observation, Outcome, Probe, classify, hash_json
from tracefault.faults.campaign import Item, Manifest, Policy, execute_campaign, prepare
from tracefault.traces.redaction import Stage


def fixture():
    spec = OperatorSpec("test.change", "1.0.0", Domain.SQL, Stage.GENERATE,
                        Risk.SEMANTIC, Recovery.RESTORE_EXACT_INPUT, "test-v1",
                        "exact input", "replace text")
    registry = Registry([Operator(spec, lambda c: (Choice("change", c.before + "!"),))])
    ctx = Context(Domain.SQL, Stage.GENERATE, "case", "before", 7)
    return registry, registry.plan(spec.operator_id, spec.version, ctx)


def observation(plan, scope, *, baseline, result="healthy", outcome=Outcome.COMPLETED,
                effects=(), environment="env", state_before="state", state_after="state",
                error_code=None):
    h = plan.before_sha256 if baseline else plan.after_sha256
    return Observation(input_sha256=h, environment_sha256=digest(environment),
                       evidence_sha256=hash_json([scope, baseline, h, result, outcome.value,
                                                  effects, environment, state_before, state_after, error_code]),
                       state_before_sha256=digest(state_before),
                       state_after_sha256=digest(state_after), outcome=outcome,
                       result_sha256=digest(result) if outcome == Outcome.COMPLETED else None,
                       effects=effects, error_code=error_code)


def probe(plan, scope="s1", **kwargs):
    return Probe(scope=scope, expected_result_sha256=digest("healthy"), allowed_effects=("own",),
                 baseline=observation(plan, scope, baseline=True, effects=("own",)),
                 candidate=observation(plan, scope, baseline=False, **kwargs))


class WitnessTests(unittest.TestCase):
    def setUp(self):
        self.registry, self.plan = fixture()

    def classify(self, *probes, scopes=("s1",), equivalent=False):
        return classify(self.plan, probes, required_scopes=scopes,
                        observer_version="independent-v1", scoped_equivalent_control=equivalent)

    def test_counterexample(self):
        w = self.classify(probe(self.plan, result="wrong"))
        self.assertEqual((w.validity, w.basis, w.known_bad), (V.VALID_NON_EQUIVALENT, Basis.COUNTEREXAMPLE, True))
        self.assertEqual(w.reference(self.plan).witness_sha256, w.witness_sha256)

    def test_observed_policy_effect_even_with_matching_result(self):
        w = self.classify(probe(self.plan, effects=("foreign", "own")))
        self.assertEqual(w.validity, V.VALID_POLICY_VIOLATION)
        self.assertEqual(w.forbidden_effects, (("s1", "foreign"),))
        self.assertTrue(w.known_bad)

    def test_scoped_equivalence_not_universal(self):
        p = probe(self.plan, effects=("own",))
        self.assertEqual(self.classify(p, equivalent=True).validity, V.EQUIVALENT)
        w = self.classify(p)
        self.assertEqual((w.validity, w.basis), (V.INCONCLUSIVE, Basis.NO_DISCRIMINATING_WITNESS))
        self.assertFalse(w.known_bad)

    def test_rejected_and_unavailable_are_not_known_bad(self):
        for outcome, expected in ((Outcome.REJECTED, V.UNREACHABLE_INVALID),
                                  (Outcome.UNAVAILABLE, V.INCONCLUSIVE)):
            w = self.classify(probe(self.plan, outcome=outcome, error_code="DENIED"))
            self.assertEqual(w.validity, expected)
            self.assertFalse(w.known_bad)

    def test_missing_scope_invalid_baseline_drift_and_mixed_outcomes(self):
        good = probe(self.plan, result="wrong")
        bad = probe(self.plan, "s2", outcome=Outcome.REJECTED, error_code="DENIED")
        unhealthy = good.model_copy(update={"expected_result_sha256": digest("different")})
        for w in (self.classify(good, scopes=("s1", "s2")),
                  self.classify(good, bad, scopes=("s1", "s2")),
                  self.classify(unhealthy),
                  self.classify(probe(self.plan, result="wrong", environment="drift")),
                  self.classify(probe(self.plan, result="wrong", state_before="drift", state_after="drift")),
                  self.classify(probe(self.plan, result="wrong", state_after="drift"))):
            self.assertEqual(w.validity, V.INCONCLUSIVE)
            self.assertFalse(w.known_bad)

    def test_lineage_and_duplicate_scope_rejected(self):
        p = probe(self.plan)
        q = Probe.model_validate(p.model_dump() | {"candidate": p.candidate.model_dump() |
                                                    {"input_sha256": digest("other")}})
        for args in ((p, p), (q,), (probe(self.plan, "unexpected"),)):
            with self.assertRaises(ValueError):
                self.classify(*args)

    def test_digest_order_independent_and_evidence_bound(self):
        a, b = probe(self.plan, result="wrong"), probe(self.plan, "s2")
        x = self.classify(a, b, scopes=("s1", "s2"))
        y = self.classify(b, a, scopes=("s2", "s1"))
        self.assertEqual(x, y)
        z = self.classify(probe(self.plan, result="different"), b, scopes=("s1", "s2"))
        self.assertNotEqual(x.witness_sha256, z.witness_sha256)

    def test_failed_observation_cannot_claim_effect(self):
        with self.assertRaises(ValueError):
            observation(self.plan, "s1", baseline=False, outcome=Outcome.REJECTED,
                        error_code="DENIED", effects=("foreign",))


class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.registry, _ = fixture()
        self.item = Item("test.change", "1.0.0", Domain.SQL, Stage.GENERATE,
                         "case", "before", ("s1", "s2"))
        self.other = replace(self.item, case_id="case2")
        self.policy = Policy("local", "1.0.0", (Domain.SQL,), (Risk.SEMANTIC,), 2, 4, 10000)
        self.manifest = Manifest("campaign", 42, "independent-v1", self.policy,
                                 (self.item, self.other))

    def test_reproducible_plan_and_results(self):
        def observe(item, plan, scope):
            return probe(plan, scope, result="wrong" if item.case_id == "case" else "healthy")
        a = execute_campaign(self.registry, self.manifest, observe)
        b = execute_campaign(self.registry, replace(self.manifest, items=tuple(reversed(self.manifest.items))), observe)
        self.assertEqual(a, b)
        self.assertEqual((a.status, a.planned, a.probes_attempted, a.known_bad), ("COMPLETED", 2, 4, 1))
        self.assertNotEqual(prepare(self.registry, replace(self.manifest, seed=43))[0], a.manifest_sha256)

    def test_budget_and_duplicate_rejected_before_observer(self):
        with self.assertRaises(ValueError):
            replace(self.manifest, items=(self.item, self.item))
        with self.assertRaises(ValueError):
            replace(self.manifest, policy=replace(self.policy, max_probes=3))
        called = []
        denied = replace(self.manifest, policy=replace(self.policy, risks=(Risk.INVALID_INPUT,)))
        with self.assertRaises(ValueError):
            execute_campaign(self.registry, denied, lambda *a: called.append(a))
        self.assertEqual(called, [])

    def test_observer_failure_does_not_count(self):
        def broken(*args):
            raise RuntimeError("private data")
        r = execute_campaign(self.registry, self.manifest, broken)
        self.assertEqual((r.status, r.known_bad, r.probes_attempted), ("INCOMPLETE", 0, 2))
        self.assertTrue(all(x.error == "OBSERVATION_FAILED" and x.witness is None for x in r.records))

    def test_cancellation_stops_without_counting_partial_witness(self):
        called = []
        def observe(item, plan, scope):
            called.append(scope)
            return probe(plan, scope, result="wrong")
        r = execute_campaign(self.registry, self.manifest, observe, cancelled=lambda: bool(called))
        self.assertEqual((r.status, r.known_bad, r.probes_attempted), ("CANCELLED", 0, 1))

    def test_wrong_scope_rejected(self):
        r = execute_campaign(self.registry, self.manifest, lambda i,p,s: probe(p, "wrong"))
        self.assertEqual((r.status, r.known_bad), ("INCOMPLETE", 0))

    def test_elapsed_budget_discards_late_witness(self):
        import time
        manifest = replace(self.manifest, policy=replace(self.policy, max_elapsed_ms=1))
        def observe(item, plan, scope):
            time.sleep(.01)
            return probe(plan, scope, result="wrong")
        r = execute_campaign(self.registry, manifest, observe)
        self.assertEqual((r.status, r.known_bad), ("BUDGET_EXHAUSTED", 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
