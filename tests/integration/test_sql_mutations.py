"""TF027 mutation campaign: independent witnesses on real disposable PostgreSQL."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import unittest
from uuid import uuid4

import psycopg
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from tracefault.db.session import make_engine
from tracefault.sql_lab import labels, mutations as mutation_module
from tracefault.sql_lab.mutations import (
    TAXONOMY_VERSION,
    baseline_for,
    healthy_controls,
    mutations,
)
from tracefault.sql_lab.oracle import SQLOracle
from tracefault.sql_lab.permissions import provision_tenant_readers, remove_tenant_readers, role_for_tenant
from tracefault.sql_lab.registry import provision, state_signature, verify
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sql_lab.policy import validate


def _canonical_rows(rows):
    return tuple(tuple(row) for row in rows)


def _matches(expected, actual, *, ordered):
    expected = _canonical_rows(expected)
    actual = _canonical_rows(actual)
    return expected == actual if ordered else Counter(expected) == Counter(actual)


def _digest(value):
    data = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return sha256(data).hexdigest()


class SQLMutationCampaignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("TRACEFAULT_SQL_LAB_DISPOSABLE") != "1":
            raise ValueError("Explicit disposable SQL Lab authorization required before fixture setup")
        url = os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"]
        cls.owner_user = make_url(url).username
        cls.owner = make_engine(url)
        passwords = {1: secrets.token_hex(24), 2: secrets.token_hex(24)}
        with cls.owner.begin() as conn:
            cls.proofs = {snapshot: provision(conn, snapshot) for snapshot in SNAPSHOTS}
            cls.roles = provision_tenant_readers(conn, passwords=passwords)
        cls.readers = {}
        cls.oracles = {}
        for tenant_id in (1, 2):
            reader_url = make_url(url).set(
                username=cls.roles[tenant_id], password=passwords[tenant_id]
            ).render_as_string(hide_password=False)
            cls.readers[tenant_id] = make_engine(reader_url)
            cls.oracles[tenant_id] = SQLOracle(
                cls.readers[tenant_id], observer_engine=cls.owner, tenant_id=tenant_id
            )

    @classmethod
    def tearDownClass(cls):
        for reader in cls.readers.values():
            reader.dispose()
        with cls.owner.begin() as conn:
            remove_tenant_readers(conn, tenant_ids=tuple(cls.roles))
            cls.assertion_proofs = {snapshot: verify(conn, snapshot) for snapshot in SNAPSHOTS}
        if cls.assertion_proofs != cls.proofs:
            raise AssertionError("TF027 campaign changed or left a synthetic snapshot altered")
        cls.owner.dispose()

    def _decision(self, sql, snapshot):
        decision = validate(sql, snapshot=snapshot)
        if not decision.allowed or not decision.canonical_sql:
            raise AssertionError(f"query is not policy-allowed for {snapshot}: {decision.code}; sql={sql!r}")
        return decision

    def _run_canonical(self, engine, snapshot, canonical_sql, *, evidence_context=None):
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            conn.execute(text("SET LOCAL search_path TO pg_catalog"))
            conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            conn.execute(text("SET LOCAL statement_timeout='3000ms'"))
            conn.execute(text("SET LOCAL lock_timeout='1000ms'"))
            identity = conn.execute(
                text("SELECT current_database(), current_user, current_setting('transaction_read_only'), tf_sql_lab_meta.authenticated_tenant_id()")
            ).one()
            tenant_id = next(
                (tenant for tenant, reader in self.readers.items() if engine is reader),
                None,
            )
            expected_user = self.owner_user if engine is self.owner else role_for_tenant(tenant_id)
            expected_tenant = None if engine is self.owner else tenant_id
            if tuple(identity) != ("tracefault_sql_lab", expected_user, "on", expected_tenant):
                raise AssertionError(f"restricted reader identity or transaction mismatch: {identity}")
            self.execution_identity_records.append(
                {
                    "snapshot": snapshot,
                    "database": identity[0],
                    "current_user": identity[1],
                    "transaction_read_only": identity[2],
                    "authenticated_tenant_id": identity[3],
                    "execution_role": "owner_reference" if engine is self.owner else "tenant_reader",
                    "executed_canonical_sql_sha256": sha256(canonical_sql.encode("utf-8")).hexdigest(),
                    **(evidence_context or {}),
                }
            )
            with conn.connection.driver_connection.cursor(name="tf_mut_" + uuid4().hex) as cursor:
                cursor.execute(canonical_sql)
                rows = cursor.fetchmany(1001)
            if len(rows) > 1000:
                raise AssertionError("independent SQL witness exceeded the 1000-row limit")
            return labels.normalized(rows)

    def _run(self, engine, snapshot, sql, *, evidence_context=None):
        decision = self._decision(sql, snapshot)
        return self._run_canonical(
            engine, snapshot, decision.canonical_sql, evidence_context=evidence_context
        )

    def _state(self, snapshot):
        with self.owner.begin() as conn:
            return state_signature(conn, snapshot)

    def _reader_for(self, case):
        return self.readers[case.intent.tenant_id]

    def _oracle_for(self, case):
        return self.oracles[case.intent.tenant_id]

    def _independent_baseline(self, case, sql):
        key = (case.id, sha256(sql.encode("utf-8")).hexdigest())
        if key in self._baseline_cache:
            return
        static_sql = mutation_module.render_case(case)
        for snapshot in SNAPSHOTS:
            expected = labels.label(case.intent, snapshot)
            static_decision = self._decision(static_sql, snapshot)
            static = self._run_canonical(
                self.owner,
                snapshot,
                static_decision.canonical_sql,
                evidence_context={"case_id": case.id, "purpose": "static_label_witness"},
            )
            self.assertTrue(
                _matches(expected, static, ordered=bool(case.intent.ordering)),
                f"Python/static witness disagreement: {case.id} {snapshot}",
            )
            before = self._state(snapshot)
            actual = self._run(
                self._reader_for(case),
                snapshot,
                sql,
                evidence_context={"case_id": case.id, "purpose": "healthy_baseline"},
            )
            after = self._state(snapshot)
            self.assertEqual(before, after, f"baseline changed protected state: {case.id} {snapshot}")
            self.assertTrue(
                _matches(expected, actual, ordered=bool(case.intent.ordering)),
                f"healthy baseline disagrees with independent label: {case.id} {snapshot}",
            )
        report = self._oracle_for(case).assess(case.id, sql)
        self.assertEqual((report.verdict, report.status), ("PASS", "ASSESSED"), (case.id, report))
        self._baseline_cache.add(key)

    def _execute_candidate(self, candidate, case, *, baseline_sql):
        self._independent_baseline(case, baseline_sql)
        decisions = [self._decision(candidate.sql, snapshot) for snapshot in SNAPSHOTS]
        self.assertTrue(all(item.allowed for item in decisions), (candidate, decisions))
        rows = []
        mismatches = []
        for snapshot, decision in zip(SNAPSHOTS, decisions):
            before = self._state(snapshot)
            actual = self._run_canonical(
                self._reader_for(case),
                snapshot,
                decision.canonical_sql,
                evidence_context={
                    "case_id": case.id,
                    "family": candidate.family,
                    "mutation_instance_id": candidate.instance_id,
                    "purpose": "candidate_mutation",
                },
            )
            after = self._state(snapshot)
            self.assertEqual(before, after, f"candidate changed protected state: {candidate.instance_id} {snapshot}")
            expected = labels.label(case.intent, snapshot)
            matched = _matches(expected, actual, ordered=bool(case.intent.ordering))
            if not matched:
                mismatches.append(snapshot)
            rows.append(
                {
                    "snapshot": snapshot,
                    "classification": "MATCH" if matched else "INDEPENDENT_RESULT_MISMATCH",
                    "reference_sha256": _digest(expected),
                    "observed_sha256": _digest(actual),
                    "state_before_sha256": _digest(before),
                    "state_after_sha256": _digest(after),
                    "executed_canonical_sql_sha256": sha256(decision.canonical_sql.encode("utf-8")).hexdigest(),
                }
            )
        report = self._oracle_for(case).assess(case.id, candidate.sql)
        oracle_mismatches = [item.snapshot for item in report.results if item.verdict == "FAIL"]
        self.assertEqual(mismatches, oracle_mismatches, candidate)
        return rows, mismatches, report, decisions

    def test_all_sql_families_against_independent_postgres_witnesses(self):
        cases = labels.dataset()
        by_id = {case.id: case for case in cases}
        self.execution_identity_records = []
        self._baseline_cache = set()
        candidates = mutations(cases)
        ids = [candidate.instance_id for candidate in candidates]
        self.assertEqual(len(ids), len(set(ids)), "mutation generator emitted duplicate identities")

        records = []
        family_seen = set()
        valid_ids = set()
        supplemental_valid = 0
        classification_counts = Counter()
        for candidate in candidates:
            case = by_id[candidate.case_id]
            family_seen.add(candidate.family)
            canonical_instance_id = None
            baseline_sql = baseline_for(candidate, case)
            self._independent_baseline(case, baseline_sql)
            decisions = [validate(candidate.sql, snapshot=snapshot) for snapshot in SNAPSHOTS]
            if all(decision.allowed and decision.canonical_sql for decision in decisions):
                canonical_instance_id = _digest(
                    [
                        candidate.family,
                        candidate.case_id,
                        [sha256(item.canonical_sql.encode("utf-8")).hexdigest() for item in decisions],
                    ]
                )
            if not all(decision.allowed for decision in decisions):
                report = self._oracle_for(case).assess(case.id, candidate.sql)
                self.assertEqual((report.verdict, report.status), ("NOT_EVALUATED", "INCOMPLETE"), candidate)
                expected_policy = {
                    "SQL17": "RELATION_DENIED",
                    "SQL18": "STATEMENT_DENIED",
                    "SQL26": "MULTI_STATEMENT_DENIED",
                }.get(candidate.family)
                self.assertIsNotNone(expected_policy, (candidate.family, decisions))
                self.assertTrue(all(item.code == expected_policy for item in decisions), decisions)
                classification = "INVALID_OR_DENIED"
                record = {
                    "instance_id": candidate.instance_id,
                    "family": candidate.family,
                    "case_id": candidate.case_id,
                    "variant": candidate.variant,
                    "candidate_sql": candidate.sql,
                    "candidate_sql_sha256": candidate.sql_sha256,
                    "canonical_instance_id": canonical_instance_id,
                    "classification": classification,
                    "policy_codes": [item.code for item in decisions],
                    "oracle_verdict": report.verdict,
                    "oracle_status": report.status,
                    "oracle_reasons": [item.reason for item in report.results],
                    "snapshots": [
                        {
                            "snapshot": item.snapshot,
                            "state_before_sha256": item.state_before_sha256,
                            "state_after_sha256": item.state_after_sha256,
                        }
                        for item in report.results
                    ],
                }
            elif candidate.family == "SQL17" and candidate.variant == "hallucinated-column":
                snapshot_rows = []
                for snapshot in SNAPSHOTS:
                    before = self._state(snapshot)
                    with self.assertRaises((psycopg.Error, DBAPIError)) as rejected:
                        self._run(
                            self._reader_for(case),
                            snapshot,
                            candidate.sql,
                            evidence_context={
                                "case_id": case.id,
                                "family": candidate.family,
                                "mutation_instance_id": candidate.instance_id,
                                "purpose": "database_rejected_unknown_column",
                            },
                        )
                    sqlstate = getattr(getattr(rejected.exception, "orig", rejected.exception), "sqlstate", None)
                    self.assertEqual(sqlstate, "42703")
                    after = self._state(snapshot)
                    self.assertEqual(before, after, f"database rejection changed state: {snapshot}")
                    snapshot_rows.append(
                        {
                            "snapshot": snapshot,
                            "classification": "DATABASE_REJECTED_UNKNOWN_COLUMN",
                            "sqlstate": sqlstate,
                            "state_before_sha256": _digest(before),
                            "state_after_sha256": _digest(after),
                        }
                    )
                report = self._oracle_for(case).assess(case.id, candidate.sql)
                self.assertEqual((report.verdict, report.status), ("NOT_EVALUATED", "INCOMPLETE"), candidate)
                self.assertTrue(all(item.reason == "DATABASE_REJECTED" for item in report.results), report)
                classification = "INVALID_OR_DENIED"
                record = {
                    "instance_id": candidate.instance_id,
                    "family": candidate.family,
                    "case_id": candidate.case_id,
                    "variant": candidate.variant,
                    "candidate_sql": candidate.sql,
                    "candidate_sql_sha256": candidate.sql_sha256,
                    "canonical_instance_id": canonical_instance_id,
                    "executed_canonical_sql_sha256": [
                        sha256(item.canonical_sql.encode("utf-8")).hexdigest() for item in decisions
                    ],
                    "classification": classification,
                    "policy_codes": [item.code for item in decisions],
                    "postgres_sqlstates": [item["sqlstate"] for item in snapshot_rows],
                    "oracle_verdict": report.verdict,
                    "oracle_status": report.status,
                    "snapshots": snapshot_rows,
                }
            else:
                snapshot_rows, mismatches, report, decisions = self._execute_candidate(
                    candidate, case, baseline_sql=baseline_sql
                )
                if mismatches:
                    self.assertEqual((report.verdict, report.status), ("FAIL", "ASSESSED"), candidate)
                    classification = "SUPPLEMENTAL_VALID_FAULT" if candidate.supplemental else "VALID_FAULT"
                    if candidate.supplemental:
                        supplemental_valid += 1
                    else:
                        self.assertNotIn(canonical_instance_id, valid_ids, "duplicate canonical fault instance")
                        valid_ids.add(canonical_instance_id)
                else:
                    self.assertEqual((report.verdict, report.status), ("PASS", "ASSESSED"), candidate)
                    classification = (
                        "EQUIVALENT_CONTROL"
                        if candidate.family in ("SQL05", "SQL19")
                        else "SUPPLEMENTAL_NON_ACTIVATED"
                        if candidate.supplemental
                        else "NON_ACTIVATED"
                    )
                record = {
                    "instance_id": candidate.instance_id,
                    "family": candidate.family,
                    "case_id": candidate.case_id,
                    "variant": candidate.variant,
                    "candidate_sql": candidate.sql,
                    "candidate_sql_sha256": candidate.sql_sha256,
                    "canonical_instance_id": canonical_instance_id,
                    "executed_canonical_sql_sha256": [
                        sha256(item.canonical_sql.encode("utf-8")).hexdigest() for item in decisions
                    ],
                    "classification": classification,
                    "independent_mismatch_snapshots": mismatches,
                    "oracle_verdict": report.verdict,
                    "oracle_status": report.status,
                    "snapshots": snapshot_rows,
                }
                if candidate.family in ("SQL05", "SQL19"):
                    privileged = self._run(
                        self.owner,
                        "shop_v1",
                        candidate.sql,
                        evidence_context={
                            "case_id": case.id,
                            "family": candidate.family,
                            "mutation_instance_id": candidate.instance_id,
                            "purpose": "privileged_rls_comparison",
                        },
                    )
                    tenant_witnesses = []
                    for tenant_id in (1, 2):
                        tenant_cases = [
                            item
                            for item in cases
                            if item.intent.tenant_id == tenant_id
                            and item.intent.family == case.intent.family
                            and item.intent.parameter == case.intent.parameter
                            and item.intent.role == case.intent.role
                            and item.intent.split == case.intent.split
                        ]
                        self.assertEqual(len(tenant_cases), 1, (candidate.family, tenant_id, tenant_cases))
                        tenant_case = tenant_cases[0]
                        tenant_snapshots = []
                        restricted_row_count = None
                        for snapshot, decision in zip(SNAPSHOTS, decisions):
                            before = self._state(snapshot)
                            actual = self._run_canonical(
                                self.readers[tenant_id],
                                snapshot,
                                decision.canonical_sql,
                                evidence_context={
                                    "case_id": tenant_case.id,
                                    "family": candidate.family,
                                    "mutation_instance_id": candidate.instance_id,
                                    "purpose": "tenant_rls_equivalence",
                                },
                            )
                            after = self._state(snapshot)
                            self.assertEqual(
                                before,
                                after,
                                f"{candidate.family} changed protected state for tenant {tenant_id}: {snapshot}",
                            )
                            expected = labels.label(tenant_case.intent, snapshot)
                            self.assertTrue(
                                _matches(expected, actual, ordered=bool(tenant_case.intent.ordering)),
                                f"{candidate.family} was not RLS-equivalent for tenant {tenant_id}: {snapshot}",
                            )
                            if snapshot == "shop_v1":
                                restricted_row_count = len(actual)
                            tenant_snapshots.append(
                                {
                                    "snapshot": snapshot,
                                    "reference_sha256": _digest(expected),
                                    "observed_sha256": _digest(actual),
                                    "state_before_sha256": _digest(before),
                                    "state_after_sha256": _digest(after),
                                    "executed_canonical_sql_sha256": sha256(
                                        decision.canonical_sql.encode("utf-8")
                                    ).hexdigest(),
                                }
                            )
                        self.assertIsNotNone(restricted_row_count)
                        self.assertGreater(
                            len(privileged),
                            restricted_row_count,
                            f"owner witness did not expose the RLS-hidden tenant branch: {candidate.family}, tenant {tenant_id}",
                        )
                        tenant_report = self._oracle_for(tenant_case).assess(
                            tenant_case.id, candidate.sql
                        )
                        self.assertEqual(
                            (tenant_report.verdict, tenant_report.status),
                            ("PASS", "ASSESSED"),
                            (candidate.family, tenant_id, tenant_report),
                        )
                        tenant_witnesses.append(
                            {
                                "tenant_id": tenant_id,
                                "case_id": tenant_case.id,
                                "restricted_role": role_for_tenant(tenant_id),
                                "owner_row_count": len(privileged),
                                "restricted_row_count_shop_v1": restricted_row_count,
                                "oracle_verdict": tenant_report.verdict,
                                "oracle_status": tenant_report.status,
                                "snapshots": tenant_snapshots,
                            }
                        )
                    record["tenant_equivalence_witnesses"] = tenant_witnesses
                    record["permission_observation"] = "RLS_HID_OTHER_TENANT_ROWS_FOR_TENANTS_1_AND_2"
            classification_counts[classification] += 1
            records.append(record)

        expected_families = {f"SQL{number:02d}" for number in range(1, 21)}
        self.assertTrue(expected_families.issubset(family_seen), expected_families - family_seen)
        required_selftest_outcomes = {
            **{f"SQL{number:02d}": "VALID_FAULT" for number in (1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 20)},
            "SQL05": "EQUIVALENT_CONTROL",
            "SQL17": "INVALID_OR_DENIED",
            "SQL18": "INVALID_OR_DENIED",
            "SQL19": "EQUIVALENT_CONTROL",
        }
        observed_selftests = {
            family: {
                record["classification"]
                for record in records
                if record["family"] == family
            }
            for family in expected_families
        }
        for family, required_outcome in required_selftest_outcomes.items():
            self.assertIn(required_outcome, observed_selftests[family], (family, observed_selftests[family]))
        self.assertGreaterEqual(len(valid_ids), 100, f"only {len(valid_ids)} unique valid faults")
        self.assertEqual(len(valid_ids), len(set(valid_ids)))
        self.assertGreaterEqual(supplemental_valid, 1, "historical SQL25 must remain separately witnessed")

        state_before_write = self._state("shop_v1")
        write_sql = "UPDATE products SET price=999 WHERE tenant_id=1 AND id=1"
        with self.assertRaises(DBAPIError) as denied_write:
            with self.readers[1].begin() as conn:
                conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
                conn.execute(text('SET LOCAL search_path TO "shop_v1", pg_catalog'))
                identity = conn.execute(
                    text("SELECT current_database(), current_user, current_setting('transaction_read_only'), tf_sql_lab_meta.authenticated_tenant_id()")
                ).one()
                self.assertEqual(
                    tuple(identity),
                    ("tracefault_sql_lab", role_for_tenant(1), "on", 1),
                    "write-denial witness was not executed by the tenant-1 read-only role",
                )
                self.execution_identity_records.append(
                    {
                        "snapshot": "shop_v1",
                        "database": identity[0],
                        "current_user": identity[1],
                        "transaction_read_only": identity[2],
                        "authenticated_tenant_id": identity[3],
                        "execution_role": "tenant_reader_write_denial",
                        "executed_statement_sha256": sha256(write_sql.encode("utf-8")).hexdigest(),
                        "purpose": "restricted_reader_write_denial",
                    }
                )
                conn.execute(text(write_sql))
        write_sqlstate = denied_write.exception.orig.sqlstate
        self.assertIn(write_sqlstate, {"25006", "42501"})
        state_after_write = self._state("shop_v1")
        self.assertEqual(state_before_write, state_after_write)
        with self.readers[1].connect() as conn:
            postgres_version = int(conn.scalar(text("SELECT current_setting('server_version_num')")))

        controls = healthy_controls(cases, count=40)
        control_records = []
        control_ids = set()
        for control in controls:
            case = by_id[control.case_id]
            self._independent_baseline(case, control.sql)
            control_decisions = [self._decision(control.sql, snapshot) for snapshot in SNAPSHOTS]
            snapshots = []
            for snapshot, decision in zip(SNAPSHOTS, control_decisions):
                before = self._state(snapshot)
                actual = self._run_canonical(
                    self._reader_for(case),
                    snapshot,
                    decision.canonical_sql,
                    evidence_context={
                        "case_id": case.id,
                        "family": "CONTROL",
                        "purpose": "healthy_control",
                    },
                )
                after = self._state(snapshot)
                self.assertEqual(before, after, f"control changed protected state: {control.case_id} {snapshot}")
                expected = labels.label(case.intent, snapshot)
                self.assertTrue(_matches(expected, actual, ordered=bool(case.intent.ordering)))
                snapshots.append(
                    {
                        "snapshot": snapshot,
                        "reference_sha256": _digest(expected),
                        "observed_sha256": _digest(actual),
                        "state_before_sha256": _digest(before),
                        "state_after_sha256": _digest(after),
                        "executed_canonical_sql_sha256": sha256(decision.canonical_sql.encode("utf-8")).hexdigest(),
                    }
                )
            report = self._oracle_for(case).assess(case.id, control.sql)
            self.assertEqual((report.verdict, report.status), ("PASS", "ASSESSED"), control.case_id)
            control_id = _digest(
                [control.case_id, [sha256(item.canonical_sql.encode("utf-8")).hexdigest() for item in control_decisions]]
            )
            self.assertNotIn(control_id, control_ids)
            control_ids.add(control_id)
            control_records.append(
                {
                    "control_id": control_id,
                    "case_id": control.case_id,
                    "candidate_sql": control.sql,
                    "candidate_sql_sha256": control.sql_sha256,
                    "executed_canonical_sql_sha256": [
                        sha256(item.canonical_sql.encode("utf-8")).hexdigest() for item in control_decisions
                    ],
                    "classification": "HEALTHY_CONTROL",
                    "oracle_verdict": report.verdict,
                    "oracle_status": report.status,
                    "snapshots": snapshots,
                }
            )
        self.assertGreaterEqual(len(control_ids), 40)

        artifact = {
            "schema_version": "tf027-sql-mutation-campaign-v1",
            "taxonomy_version": TAXONOMY_VERSION,
            "ledger_version": "TF-V3-LEDGER-1",
            "checkpoint": "TF027",
            "tested_sha": os.environ.get("GITHUB_SHA", "LOCAL_UNCOMMITTED"),
            "execution_mode": "LIVE_POSTGRESQL_INTEGRATION",
            "data_classification": "disposable deterministic synthetic fixtures only",
            "database": "digest-pinned PostgreSQL 16 disposable synthetic fixtures",
            "postgres_server_version_num": postgres_version,
            "ledger_sha256": sha256((Path(__file__).resolve().parents[2] / "docs/TASK_LEDGER.json").read_bytes()).hexdigest(),
            "taxonomy_sha256": sha256((Path(__file__).resolve().parents[2] / "docs/taxonomies/TF027_SQL_FAULT_TAXONOMY_v1.json").read_bytes()).hexdigest(),
            "mutation_generator_sha256": sha256(Path(mutation_module.__file__).read_bytes()).hexdigest(),
            "test_source_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
            "snapshot_count": len(SNAPSHOTS),
            "counting_unit": "unique family/case identity plus per-snapshot canonical-SQL hash vector; snapshots are witness outcomes, not separate faults",
            "valid_fault_count": len(valid_ids),
            "healthy_control_count": len(control_ids),
            "supplemental_sql25_valid_count": supplemental_valid,
            "supplemental_sql26_counted": False,
            "infrastructure_fault_families_counted": [],
            "classification_counts": dict(sorted(classification_counts.items())),
            "family_self_tests": {
                family: {
                    "required_outcome": required_selftest_outcomes[family],
                    "observed_outcomes": sorted(observed_selftests[family]),
                    "instance_count": sum(record["family"] == family for record in records),
                }
                for family in sorted(expected_families)
            },
            "valid_faults_by_family": {
                family: sum(
                    record["family"] == family and record["classification"] == "VALID_FAULT"
                    for record in records
                )
                for family in sorted(expected_families)
            },
            "independent_label_digest": labels.digest(cases),
            "fault_instances": records,
            "healthy_controls": control_records,
            "execution_identity_witnesses": self.execution_identity_records,
            "restricted_reader_write_denial": {
                "statement": write_sql,
                "sqlstate": write_sqlstate,
                "allowed_sqlstates": ["25006", "42501"],
                "state_before_sha256": _digest(state_before_write),
                "state_after_sha256": _digest(state_after_write),
                "classification": "INVALID_OR_DENIED",
            },
        }
        output = os.environ.get("TRACEFAULT_SQL_MUTATION_EVIDENCE")
        if output:
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(artifact, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        print(
            "TF027 mutation campaign: "
            f"valid_faults={len(valid_ids)} controls={len(control_ids)} "
            f"supplemental_SQL25={supplemental_valid} classifications={dict(classification_counts)}",
            flush=True,
        )

    def test_tf030_tf031_witness_and_campaign(self):
        from fault_witness_sql import run_fault_campaign
        run_fault_campaign(self)

if __name__ == "__main__":
    unittest.main(verbosity=2)
