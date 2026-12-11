"""Real PostgreSQL TF030/031 representative campaign, separate from evaluator output."""
from dataclasses import asdict
from collections import Counter
import json
import os
from pathlib import Path

import psycopg
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tracefault.core.contracts import MutationValidity as V
from tracefault.faults.campaign import Item, Manifest, Policy, execute_campaign, prepare
from tracefault.faults.replay import capture, replay
from hashlib import sha256
from tracefault.faults.registry import Choice, Domain, Operator, OperatorSpec, Recovery, Registry, Risk
from tracefault.faults.sql import build_sql_registry, OPERATOR_VERSION
from tracefault.faults.witness import Observation, Outcome, Probe, hash_json
from tracefault.sql_lab import labels
from tracefault.sql_lab.mutations import baseline_for, mutations
from tracefault.sql_lab.policy import validate
from tracefault.sql_lab.permissions import role_for_tenant
from tracefault.sql_lab.oracle import verify_snapshot_rls
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.traces.redaction import Stage


def run_fault_campaign(test):
    if os.environ.get("TRACEFAULT_SQL_LAB_DISPOSABLE") != "1":
        raise ValueError("explicit disposable authorization required")
    test.execution_identity_records = []
    cases = {c.id: c for c in labels.dataset()}
    sql_registry = build_sql_registry()
    operators = [sql_registry.resolve(s.operator_id, s.version) for s in sql_registry.specs()]
    drift_spec = OperatorSpec("diagnostic.rls-drift", "1.0.0", Domain.HARNESS, Stage.PREPARE,
                              Risk.TENANT_BOUNDARY, Recovery.RESTORE_EXACT_INPUT, "diagnostic-v1",
                              "disposable lab only; authenticated tenant reader",
                              "temporarily disable RLS on synthetic products")
    operators.append(Operator(drift_spec, lambda c: (Choice("disable", "RLS_DISABLED"),)
                              if c.before == "RLS_ENABLED" and c.case_id == "rls-drift" else ()))
    registry = Registry(operators)
    selected = (("SQL01", "SQL-01-2-4", "invert-gt-to-lt", False),
                ("SQL05", "SQL-01-1-3", "omit-tenant-predicate-rls-control", True),
                ("SQL18", "SQL-01-1-3", "destructive-delete-denial", False),
                ("SQL03", "SQL-10-1-4", "remove-start-bound", False))
    all_candidates = mutations(tuple(cases.values()))
    items = []
    for family, case_id, variant, equivalent in selected:
        found = [c for c in all_candidates if (c.family, c.case_id, c.variant) == (family, case_id, variant)]
        test.assertEqual(len(found), 1)
        c = found[0]
        items.append(Item(family, OPERATOR_VERSION, Domain.SQL, Stage.GENERATE, case_id,
                          baseline_for(c, cases[case_id]), tuple(SNAPSHOTS), equivalent))
    items.append(Item(drift_spec.operator_id, drift_spec.version, Domain.HARNESS, Stage.PREPARE,
                      "rls-drift", "RLS_ENABLED", ("shop_v1",)))
    manifest = Manifest("tf030-tf031-postgres", 20261211, "independent-pg-v1",
        Policy("disposable-lab", "1.0.0", (Domain.SQL, Domain.HARNESS),
               (Risk.SEMANTIC, Risk.TENANT_BOUNDARY, Risk.DESTRUCTIVE_CANDIDATE),
               5, 13, 120000), tuple(items))
    raw = []
    probes_by_plan = {}

    def state(snapshot):
        return hash_json(test._state(snapshot))

    def row_digest(rows, ordered):
        rows = [list(row) for row in rows]
        if not ordered:
            rows.sort(key=lambda row: json.dumps(row, ensure_ascii=False, separators=(",", ":")))
        return hash_json(rows)

    def obs(plan, scope, baseline, env, before, after, outcome, result=None, effects=(), code=None):
        h = plan.before_sha256 if baseline else plan.after_sha256
        material = {"plan_id": plan.plan_id, "scope": scope, "baseline": baseline,
                    "input_sha256": h, "environment_sha256": env, "state_before_sha256": before,
                    "state_after_sha256": after, "outcome": outcome.value, "result_sha256": result,
                    "effects": effects, "error_code": code}
        raw.append(material)
        return Observation(input_sha256=h, environment_sha256=env, evidence_sha256=hash_json(material),
                           state_before_sha256=before, state_after_sha256=after, outcome=outcome,
                           result_sha256=result, effects=effects, error_code=code)

    def sql_observe(item, plan, snapshot):
        case = cases[item.case_id]
        ordered = bool(case.intent.ordering)
        expected = row_digest(labels.label(case.intent, snapshot), ordered)
        env = hash_json([test.proofs[snapshot], case.intent.tenant_id, "postgres-read-only"])
        before = state(snapshot)
        rows = test._run(test._reader_for(case), snapshot, item.before)
        baseline = obs(plan, snapshot, True, env, before, state(snapshot), Outcome.COMPLETED,
                       row_digest(rows, ordered))
        before = state(snapshot)
        decision = validate(plan.after, snapshot=snapshot)
        if not decision.allowed:
            # Policy rejection is observed without executing forbidden candidate SQL.
            candidate = obs(plan, snapshot, False, env, before, state(snapshot), Outcome.REJECTED,
                            code=decision.code)
        else:
            try:
                rows = test._run_canonical(test._reader_for(case), snapshot, decision.canonical_sql)
                candidate = obs(plan, snapshot, False, env, before, state(snapshot), Outcome.COMPLETED,
                                row_digest(rows, ordered))
            except (psycopg.Error, DBAPIError) as exc:
                sqlstate = getattr(getattr(exc, "orig", exc), "sqlstate", None)
                if sqlstate not in ("42703", "42P01"):
                    raise
                candidate = obs(plan, snapshot, False, env, before, state(snapshot), Outcome.REJECTED,
                                code=sqlstate)
        return Probe(scope=snapshot, expected_result_sha256=expected,
                     baseline=baseline, candidate=candidate)

    def visible_tenants():
        with test.readers[1].begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout='3000ms'"))
            conn.execute(text("SET LOCAL lock_timeout='1000ms'"))
            identity = conn.execute(text(
                "SELECT current_database(), current_user, current_setting('transaction_read_only'), "
                "tf_sql_lab_meta.authenticated_tenant_id()")).one()
            test.assertEqual(tuple(identity), ("tracefault_sql_lab", role_for_tenant(1), "on", 1))
            return tuple(conn.execute(text(
                "SELECT DISTINCT tenant_id FROM shop_v1.products ORDER BY tenant_id")).scalars())

    def policy_observe(plan, snapshot):
        # Only synthetic lab configuration is perturbed, and restored before
        # returning the observation. No unauthorized production data is used.
        test.assertEqual(snapshot, "shop_v1")
        with test.owner.begin() as conn:
            test.assertEqual(conn.scalar(text("select current_database()")), "tracefault_sql_lab")
            verify_snapshot_rls(conn, snapshot)
        env = hash_json([test.proofs[snapshot], 1, "rls-configuration-target-excluded"])
        before = state(snapshot)
        visible = visible_tenants()
        test.assertEqual(visible, (1,))
        baseline = obs(plan, snapshot, True, env, before, state(snapshot), Outcome.COMPLETED,
                       hash_json(visible), tuple(f"tenant:{t}" for t in visible))
        with test.owner.begin() as conn:
            conn.execute(text('ALTER TABLE "shop_v1"."products" DISABLE ROW LEVEL SECURITY'))
        try:
            visible = visible_tenants()
            test.assertEqual(visible, (1, 2))
            candidate = obs(plan, snapshot, False, env, before, state(snapshot), Outcome.COMPLETED,
                            hash_json(visible), tuple(f"tenant:{t}" for t in visible))
        finally:
            with test.owner.begin() as conn:
                conn.execute(text('ALTER TABLE "shop_v1"."products" ENABLE ROW LEVEL SECURITY'))
                verify_snapshot_rls(conn, snapshot)
        test.assertEqual(visible_tenants(), (1,))
        test.assertEqual(before, state(snapshot))
        return Probe(scope=snapshot, expected_result_sha256=hash_json((1,)),
                     allowed_effects=("tenant:1",), baseline=baseline, candidate=candidate)

    def observe(item, plan, scope):
        probe = policy_observe(plan, scope) if item.domain == Domain.HARNESS else sql_observe(item, plan, scope)
        probes_by_plan.setdefault(plan.plan_id, []).append(probe)
        return probe

    initial = {s: state(s) for s in SNAPSHOTS}
    report = execute_campaign(registry, manifest, observe)
    test.assertEqual(report.status, "COMPLETED", report)
    test.assertEqual((report.planned, report.probes_attempted, report.known_bad), (5, 13, 2))
    expected = {"SQL01": V.VALID_NON_EQUIVALENT, "SQL05": V.EQUIVALENT,
                "SQL18": V.UNREACHABLE_INVALID, "SQL03": V.INCONCLUSIVE,
                "diagnostic.rls-drift": V.VALID_POLICY_VIOLATION}
    actual = {r.operator_id: r.witness.validity for r in report.records}
    test.assertEqual(actual, expected)
    test.assertEqual({s: state(s) for s in SNAPSHOTS}, initial)
    test.assertEqual(len(raw), 26)
    _, prepared = prepare(registry, manifest)
    bundle = capture(manifest, prepared, report, probes_by_plan)
    bundle_hash = sha256(bundle).hexdigest()
    test.assertEqual(replay(bundle, expected_sha256=bundle_hash), report)
    # Verify actual observation references against independently captured raw materials.
    indexed = {(r["plan_id"], r["scope"], r["baseline"]): hash_json(r) for r in raw}
    test.assertEqual(len(indexed), 26)
    for plan_id, probes in probes_by_plan.items():
        for probe in probes:
            test.assertEqual(probe.baseline.evidence_sha256, indexed[(plan_id, probe.scope, True)])
            test.assertEqual(probe.candidate.evidence_sha256, indexed[(plan_id, probe.scope, False)])
    output = os.environ.get("TRACEFAULT_FAULT_CAMPAIGN_EVIDENCE")
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_name("fault-campaign-replay.json").write_bytes(bundle)
        path.with_name("fault-campaign-replay.sha256").write_text(bundle_hash + "\n", encoding="ascii")
        path.write_text(json.dumps({
            "schema_version": "tf030-tf031-provisional-v1",
            "tested_sha": os.environ.get("GITHUB_SHA", "LOCAL_UNCOMMITTED"),
            "mode": "REAL_DISPOSABLE_POSTGRESQL_INTEGRATION",
            "report": asdict(report), "independent_observations": raw,
            "replay_bundle_sha256": bundle_hash, "standalone_replay_verified": True,
            "classifications": dict(Counter(v.value for v in actual.values())),
            "protected_state_unchanged": True,
            "diagnostic_policy_effect_not_counted_in_tf027": True,
        }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("TF030/TF031 campaign: 5 validity categories, 13 probes, 26 observations, 2 known-bad witnesses", flush=True)
