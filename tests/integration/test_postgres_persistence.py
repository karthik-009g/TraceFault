"""TF009: PostgreSQL integration only; no fixture database fallback."""
import os
import unittest
from uuid import uuid4

from alembic import command
from alembic.config import Config
from pathlib import Path
from sqlalchemy import inspect, select, text, func
from sqlalchemy.exc import IntegrityError, NoResultFound
from tracefault.core.contracts import RunManifest, CaseRecord
from tracefault.db import migrate as migrations
from tracefault.db.schema_v0001 import metadata
t = metadata.tables
from tracefault.db.repository import persist_manifest, persist_case, load_case
from tracefault.db.session import make_engine

H = "a" * 64
NOW = "2026-01-01T00:00:00Z"
EXPECTED = set("""projects sut_adapters sut_versions environment_snapshots datasets dataset_versions dataset_cases human_annotations evaluation_policies evaluators evaluator_versions fault_operators campaigns mutation_instances mutation_witnesses experiments runs case_executions oracle_results judge_results trace_spans evidence_objects hypotheses interventions replay_runs paired_comparisons release_gates gate_decisions audit_events users api_credentials_refs retention_policies oracle_evidence_links judge_evidence_links""".split())


class PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        cls.engine = make_engine(cls.url)
        with cls.engine.connect() as conn:
            db, version = conn.execute(text("select current_database(), version()")).one()
            if db != "tracefault_test" or not version.startswith("PostgreSQL"):
                raise RuntimeError("Requires dedicated PostgreSQL tracefault_test database")
            if inspect(conn).get_table_names():
                raise RuntimeError("Refusing destructive migration on nonempty test database")
            print("postgres_server=" + version, flush=True)
        migrations.migrate(cls.url, "0001")
        print("migration_initial_upgrade=0001", flush=True)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.conn = self.engine.connect()
        self.tx = self.conn.begin()
        self.addCleanup(self.conn.close)
        self.addCleanup(self.tx.rollback)
        self.p = self.add("projects", name="Synthetic", slug=str(uuid4()))
        self.other = self.add("projects", name="Other", slug=str(uuid4()))
        self.user = self.add("users", subject=str(uuid4()))
        self.adapter = self.add("sut_adapters", adapter_key="reference", capabilities={})
        self.sut = self.add("sut_versions", adapter_id=self.adapter, version="v1", configuration={})
        self.dataset = self.add("datasets", name="SQL fixture", domain="SQL")
        self.dv = self.add("dataset_versions", dataset_id=self.dataset, content_sha256=H, version="v1", provenance={})
        self.dc = self.add("dataset_cases", dataset_version_id=self.dv, case_key="case-1", split="HOLDOUT", definition={})
        self.pol = self.add("evaluation_policies", name="policy", policy_sha256=H, rules={})
        self.ev = self.add("evaluators", evaluator_key="oracle", kind="ORACLE")
        self.evv = self.add("evaluator_versions", evaluator_id=self.ev, version_sha256=H, specification={})
        self.exp = self.add("experiments", dataset_version_id=self.dv, policy_id=self.pol, name="exp", specification={})
        self.m = RunManifest.model_validate({
            "run_id": str(uuid4()), "purpose": "SUT_CAPABILITY", "execution_mode": "FIXTURE",
            "project_id": str(self.p), "sut": {"adapter": "reference", "version": "v1"},
            "evaluator_versions": {"oracle": H}, "dataset": {"id": str(self.dv), "sha256": H, "split": "HOLDOUT"},
            "environment": {"clock_utc": NOW, "role": "reader"},
            "runtime": {"python_lock_hash": H, "container_digests": [], "seed": 1, "budget_usd": "0"},
            "integrity": {"artifact_index_sha256": H, "created_at_utc": NOW},
        })
        self.env = self.add("environment_snapshots", snapshot_sha256=H, manifest=self.m.environment.model_dump(mode="json"))
        persist_manifest(self.conn, self.m, experiment_id=self.exp, environment_id=self.env, sut_version_id=self.sut)

    def add(self, table_name, **kwargs):
        ident = kwargs.pop("id", uuid4())
        if "project_id" in t[table_name].c:
            kwargs.setdefault("project_id", self.p)
        self.conn.execute(t[table_name].insert().values(id=ident, **kwargs))
        return ident

    def reject(self, table_name, **kwargs):
        with self.assertRaises(IntegrityError):
            with self.conn.begin_nested():
                self.add(table_name, **kwargs)

    def case(self, **changes):
        evidence = str(uuid4())
        value = dict(run_id=str(self.m.run_id), case_id="case-1", execution_mode="FIXTURE",
                     execution_provenance="SYNTHETIC_FIXTURE", execution_status="COMPLETED",
                     evaluation_status="ASSESSED", oracle_verdict="PASS", request_processed=True,
                     original_prompt="synthetic question", expected_semantics={}, accepted_outputs=[1],
                     refusal_conditions=[], slice_tags=[], split="HOLDOUT", retry_count=0,
                     evidence=[dict(evidence_id=evidence, sha256=H, grade="VERIFIED", media_type="application/json")],
                     oracle_observations=[dict(evaluator_id="oracle", evaluator_version=H, status="ASSESSED",
                         verdict="PASS", evidence_ids=[evidence], denominator_basis="synthetic control")])
        value.update(changes)
        return CaseRecord.model_validate(value)

    def test_all_blueprint_entities_and_alembic_revision(self):
        self.assertEqual(set(metadata.tables), EXPECTED)
        self.assertEqual(set(inspect(self.conn).get_table_names()), EXPECTED | {"alembic_version"})
        self.assertEqual(self.conn.scalar(text("select version_num from alembic_version")), "0001")
        print("metadata_tables_verified=" + str(len(EXPECTED)), flush=True)

    def test_every_table_has_primary_key_and_scope(self):
        ins = inspect(self.conn)
        for name in EXPECTED:
            self.assertEqual(ins.get_pk_constraint(name)["constrained_columns"], ["id"])
            if name not in {"projects", "users"}:
                self.assertTrue(any(f["referred_table"] == "projects" for f in ins.get_foreign_keys(name)), name)

    def test_manifest_and_case_roundtrip_with_normalized_evidence(self):
        c = self.case()
        ident = persist_case(self.conn, self.p, c)
        self.assertEqual(load_case(self.conn, self.p, ident), c)
        self.assertEqual(self.conn.scalar(select(func.count()).select_from(t["evidence_objects"]).where(t["evidence_objects"].c.case_execution_id == ident)), 1)
        self.assertEqual(self.conn.scalar(select(func.count()).select_from(t["oracle_evidence_links"]).where(t["oracle_evidence_links"].c.case_execution_id == ident)), 1)
        run = self.conn.execute(select(t["runs"]).where(t["runs"].c.id == self.m.run_id)).mappings().one()
        self.assertEqual(RunManifest.model_validate(run["manifest"]), self.m)
        self.assertEqual(run["status"], "CREATED")

    def test_cross_project_reference_rejected(self):
        self.reject("dataset_versions", project_id=self.other, dataset_id=self.dataset, content_sha256=H, version="x", provenance={})
        self.reject("sut_versions", project_id=self.other, adapter_id=self.adapter, version="x", configuration={})

    def test_same_project_wrong_dataset_lineage_rejected(self):
        other_version = self.add("dataset_versions", dataset_id=self.dataset, content_sha256=H, version="v2", provenance={})
        other_case = self.add("dataset_cases", dataset_version_id=other_version, case_key="other", split="HOLDOUT", definition={})
        self.reject("case_executions", run_id=self.m.run_id, case_id=other_case, dataset_version_id=self.dv,
                    execution_status="COMPLETED", evaluation_status="ASSESSED", oracle_verdict="PASS", retry_count=0, record={})

    def test_infrastructure_failure_cannot_pass_even_direct_sql(self):
        self.reject("case_executions", run_id=self.m.run_id, case_id=self.dc, dataset_version_id=self.dv,
                    execution_status="TIMEOUT", evaluation_status="ASSESSED", oracle_verdict="PASS", retry_count=0, record={})
        self.reject("case_executions", run_id=self.m.run_id, case_id=self.dc, dataset_version_id=self.dv,
                    execution_status="TIMEOUT", evaluation_status="ERROR", oracle_verdict="PASS", retry_count=0, record={})

    def test_invalid_status_and_negative_retry_rejected(self):
        self.reject("case_executions", run_id=self.m.run_id, case_id=self.dc, dataset_version_id=self.dv,
                    execution_status="UNKNOWN", evaluation_status="ERROR", oracle_verdict="NOT_EVALUATED", retry_count=0, record={})
        self.reject("case_executions", run_id=self.m.run_id, case_id=self.dc, dataset_version_id=self.dv,
                    execution_status="TIMEOUT", evaluation_status="ERROR", oracle_verdict="NOT_EVALUATED", retry_count=-1, record={})

    def test_duplicate_case_and_version_rejected(self):
        persist_case(self.conn, self.p, self.case())
        with self.assertRaises(IntegrityError):
            persist_case(self.conn, self.p, self.case())
        self.reject("dataset_versions", dataset_id=self.dataset, content_sha256=H, version="v1", provenance={})

    def test_bad_hash_and_plaintext_credential_rejected(self):
        self.reject("dataset_versions", dataset_id=self.dataset, content_sha256="invalid", version="bad", provenance={})
        self.reject("api_credentials_refs", provider="example", secret_ref="plaintext-example")
        self.add("api_credentials_refs", provider="example", secret_ref="env://TRACEFAULT_TEST_TOKEN")

    def test_unknown_manifest_dataset_hash_rejected(self):
        data = self.m.model_dump(mode="json")
        data["run_id"] = str(uuid4())
        data["dataset"]["sha256"] = "b"*64
        with self.assertRaises(ValueError):
            persist_manifest(self.conn, RunManifest.model_validate(data), experiment_id=self.exp, environment_id=self.env, sut_version_id=self.sut)

    def test_missing_evaluator_rolls_back_partial_case(self):
        self.conn.execute(t["evaluator_versions"].delete().where(t["evaluator_versions"].c.id == self.evv))
        with self.assertRaises(NoResultFound):
            persist_case(self.conn, self.p, self.case())
        count = self.conn.scalar(select(func.count()).select_from(t["case_executions"]).where(t["case_executions"].c.run_id == self.m.run_id))
        self.assertEqual(count, 0)

    def test_cross_project_load_rejected(self):
        ident = persist_case(self.conn, self.p, self.case())
        with self.assertRaises(NoResultFound):
            load_case(self.conn, self.other, ident)

    def test_judge_cannot_be_registered_as_independent_oracle(self):
        self.conn.execute(t["evaluators"].update().where(t["evaluators"].c.id == self.ev).values(kind="JUDGE"))
        with self.assertRaises(ValueError):
            persist_case(self.conn, self.p, self.case())

    def test_cross_case_evidence_link_rejected(self):
        c = self.case()
        first = persist_case(self.conn, self.p, c)
        first_result = self.conn.scalar(select(t["oracle_results"].c.id).where(t["oracle_results"].c.case_execution_id == first))
        second_dc = self.add("dataset_cases", dataset_version_id=self.dv, case_key="case-2", split="HOLDOUT", definition={})
        c2 = self.case(case_id="case-2")
        second = persist_case(self.conn, self.p, c2)
        self.reject("oracle_evidence_links", case_execution_id=first, result_id=first_result, evidence_id=c2.evidence[0].evidence_id)
        self.assertNotEqual(first, second)

    def test_remaining_domain_entities_linked(self):
        first = persist_case(self.conn, self.p, self.case())
        self.add("human_annotations", case_id=self.dc, reviewer_id=self.user, annotation={}, rubric_sha256=H)
        op = self.add("fault_operators", operator_key="inverse", domain="SQL", stage="GENERATED_SQL", version_sha256=H, specification={})
        camp = self.add("campaigns", dataset_version_id=self.dv, policy_id=self.pol, seed=1, specification={})
        mutation = self.add("mutation_instances", campaign_id=camp, operator_id=op, case_id=self.dc, dataset_version_id=self.dv, payload_sha256=H, validity="VALID_NON_EQUIVALENT")
        self.add("mutation_witnesses", mutation_id=mutation, witness_sha256=H, observation={})
        span = self.add("trace_spans", case_execution_id=first, stage="query", attributes={})
        self.add("trace_spans", case_execution_id=first, parent_span_id=span, stage="result", attributes={})
        hyp = self.add("hypotheses", case_execution_id=first, stage="query", grade="HYPOTHESIS", proposal={})
        intervention = self.add("interventions", hypothesis_id=hyp, specification={}, specification_sha256=H)
        d = self.m.model_dump(mode="json")
        d.update(run_id=str(uuid4()), execution_mode="COUNTERFACTUAL_REPLAY", source_run_id=str(self.m.run_id), intervention_id=str(intervention))
        candidate = RunManifest.model_validate(d)
        persist_manifest(self.conn, candidate, experiment_id=self.exp, environment_id=self.env, sut_version_id=self.sut)
        self.add("replay_runs", intervention_id=intervention, baseline_run_id=self.m.run_id, replay_run_id=candidate.run_id)
        comp = self.add("paired_comparisons", baseline_run_id=self.m.run_id, candidate_run_id=candidate.run_id, summary={})
        gate = self.add("release_gates", comparison_id=comp, policy_id=self.pol, criteria={})
        self.add("gate_decisions", gate_id=gate, reviewer_id=self.user, decision="BLOCKED", reason="synthetic")
        self.add("audit_events", actor_id=self.user, action="test", correlation_id="synthetic", details={})
        self.add("retention_policies", resource_kind="trace", ttl_seconds=60)
        self.reject("retention_policies", resource_kind="invalid", ttl_seconds=0)

    def test_non_postgres_rejected(self):
        with self.assertRaises(ValueError): make_engine("sqlite:///:memory:")


class ZMigrationRollbackTests(unittest.TestCase):
    def test_downgrade_and_reupgrade(self):
        url = os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        engine = make_engine(url)
        try:
            with engine.connect() as conn:
                self.assertEqual(conn.scalar(text("select current_database()")), "tracefault_test")
                self.assertEqual(conn.scalar(select(func.count()).select_from(t["projects"])), 0)
            migrations.migrate(url, "base", downgrade=True)
            with engine.connect() as conn:
                self.assertEqual(set(inspect(conn).get_table_names()), {"alembic_version"})
                self.assertIsNone(conn.scalar(text("select version_num from alembic_version")))
            migrations.migrate(url, "0001")
            with engine.connect() as conn:
                self.assertEqual(set(inspect(conn).get_table_names()), EXPECTED | {"alembic_version"})
                self.assertEqual(conn.scalar(text("select version_num from alembic_version")), "0001")
            print("postgres_migration_downgrade_reupgrade_verified=true", flush=True)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main(verbosity=2)
