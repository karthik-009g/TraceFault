"""TF029 registry, deterministic lineage and TF027 catalogue compatibility."""
from dataclasses import replace
import unittest

from tracefault.faults.registry import (
    Choice, Context, Domain, Operator, OperatorSpec, PreconditionsNotMet,
    Recovery, Registry, Risk, digest,
)
from tracefault.faults.sql import OPERATOR_VERSION, build_sql_registry
from tracefault.sql_lab.labels import dataset
from tracefault.sql_lab.mutations import baseline_for, mutations
from tracefault.traces.redaction import Stage


class RegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case.id: case for case in dataset()}
        cls.candidates = tuple(c for c in mutations(tuple(cls.cases.values())) if not c.supplemental)
        cls.registry = build_sql_registry()

    def context(self, candidate, seed=17):
        return Context(Domain.SQL, Stage.GENERATE, candidate.case_id,
                       baseline_for(candidate, self.cases[candidate.case_id]), seed)

    def test_all_twenty_families_registered(self):
        specs = self.registry.specs()
        self.assertEqual([s.operator_id for s in specs], [f"SQL{i:02d}" for i in range(1, 21)])
        self.assertTrue(all(s.version == OPERATOR_VERSION and s.precondition and
                            s.transformation and s.recovery == Recovery.RESTORE_EXACT_INPUT
                            for s in specs))
        risks = {s.operator_id: s.risk for s in specs}
        self.assertEqual(risks["SQL18"], Risk.DESTRUCTIVE_CANDIDATE)
        self.assertEqual(risks["SQL05"], Risk.TENANT_BOUNDARY)
        self.assertEqual(risks["SQL19"], Risk.TENANT_BOUNDARY)
        self.assertEqual(risks["SQL17"], Risk.INVALID_INPUT)

    def test_every_frozen_candidate_reachable_in_registry(self):
        for candidate in self.candidates:
            with self.subTest(family=candidate.family, case=candidate.case_id, variant=candidate.variant):
                ctx = self.context(candidate)
                choices = self.registry.resolve(candidate.family, OPERATOR_VERSION).choices(ctx)
                self.assertIn(Choice(candidate.variant, candidate.sql), choices)
                plan = self.registry.plan(candidate.family, OPERATOR_VERSION, ctx)
                self.assertIn(Choice(plan.variant, plan.after), choices)
                self.assertEqual(plan.before_sha256, digest(ctx.before))
                self.assertEqual(plan.after_sha256, digest(plan.after))
                self.assertEqual(self.registry.recover(plan, ctx.before, plan.after), ctx.before)

    def test_seed_reproducibility_and_order_independence(self):
        spec = self.registry.specs()[0]
        options = (Choice("a", "x"), Choice("b", "y"), Choice("c", "z"))
        first = Registry([Operator(spec, lambda _: options)])
        second = Registry([Operator(spec, lambda _: tuple(reversed(options)))])
        plans = []
        for seed in range(64):
            ctx = Context(Domain.SQL, Stage.GENERATE, "case", "baseline", seed)
            plan = first.plan(spec.operator_id, spec.version, ctx)
            self.assertEqual(plan, second.plan(spec.operator_id, spec.version, ctx))
            self.assertEqual(plan, first.plan(spec.operator_id, spec.version, ctx))
            plans.append(plan)
        self.assertEqual(len({p.plan_id for p in plans}), 64)
        self.assertEqual({p.variant for p in plans}, {"a", "b", "c"})

    def test_cross_registry_reproducibility(self):
        c = self.candidates[0]
        ctx = self.context(c)
        self.assertEqual(self.registry.plan(c.family, OPERATOR_VERSION, ctx),
                         build_sql_registry().plan(c.family, OPERATOR_VERSION, ctx))

    def test_exact_version_and_preconditions_fail_closed(self):
        c = self.candidates[0]
        ctx = self.context(c)
        for bad in (replace(ctx, case_id="unknown"), replace(ctx, before="different"),
                    replace(ctx, domain=Domain.RAG), replace(ctx, stage=Stage.EXECUTE)):
            with self.assertRaises(PreconditionsNotMet):
                self.registry.plan(c.family, OPERATOR_VERSION, bad)
        with self.assertRaises(PreconditionsNotMet):
            self.registry.plan(c.family, "99.0.0", ctx)
        with self.assertRaises(ValueError):
            self.registry.plan(c.family, "latest", ctx)

    def test_duplicate_registration_rejected(self):
        op = self.registry.resolve("SQL01", OPERATOR_VERSION)
        with self.assertRaises(ValueError):
            Registry([op, op])
        with self.assertRaises(ValueError):
            Registry([])

    def test_invalid_context_and_metadata_rejected(self):
        c = self.candidates[0]
        ctx = self.context(c)
        for args in (dict(seed=True), dict(seed=2**63), dict(before=""),
                     dict(before="x"*65537), dict(stage="GENERATE")):
            with self.assertRaises(ValueError):
                replace(ctx, **args)
        for args in (dict(version="latest"), dict(risk="SEMANTIC"), dict(precondition=" ")):
            with self.assertRaises(ValueError):
                replace(self.registry.specs()[0], **args)

    def test_invalid_transformation_rejected(self):
        spec = self.registry.specs()[0]
        ctx = Context(Domain.SQL, Stage.GENERATE, "case", "baseline", 1)
        for output in ((Choice("a", "baseline"),),
                       (Choice("a", "x"), Choice("a", "y")), ["not tuple"], (None,)):
            with self.assertRaises(ValueError):
                Registry([Operator(spec, lambda _: output)]).plan(spec.operator_id, spec.version, ctx)

    def test_recovery_rejects_tampered_payload_and_metadata(self):
        c = self.candidates[0]
        ctx = self.context(c)
        plan = self.registry.plan(c.family, OPERATOR_VERSION, ctx)
        for original, current in (("different", plan.after), (ctx.before, "different")):
            with self.assertRaises(ValueError):
                self.registry.recover(plan, original, current)
        with self.assertRaises(ValueError):
            replace(plan, after="different")
        with self.assertRaises(ValueError):
            replace(plan, plan_id="0"*64)

    def test_destructive_candidate_is_only_immutable_text(self):
        candidate = next(c for c in self.candidates if c.family == "SQL18")
        ctx = self.context(candidate)
        plan = self.registry.plan(candidate.family, OPERATOR_VERSION, ctx)
        self.assertEqual(plan.spec.risk, Risk.DESTRUCTIVE_CANDIDATE)
        self.assertTrue(plan.after.startswith("DELETE"))
        self.assertEqual(self.registry.recover(plan, ctx.before, plan.after), ctx.before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
