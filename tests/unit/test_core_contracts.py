"""TF008 contract tests; no external SUT/provider calls."""
import json
import unittest
from uuid import UUID

from pydantic import ValidationError

from tracefault.core.contracts import (
    Assessment, CaseRecord, EvidenceGrade, EvaluationStatus, ExecutionStatus,
    ExperimentMode, ExperimentPurpose, OracleVerdict, RunManifest,
)

H="a"*64
I="sha256:"+H
RUN="12345678-1234-4678-8234-123456789abc"
E="12345678-1234-4678-8234-123456789abd"
OTHER="12345678-1234-4678-8234-123456789abe"
TIME="2026-01-01T00:00:00Z"


def manifest(**changes):
    v=dict(run_id=RUN,purpose="SUT_CAPABILITY",execution_mode="LIVE",project_id="synthetic",
           sut={"adapter":"reference","version":"v1"},evaluator_versions={"oracle":H},
           dataset={"id":"synthetic","sha256":H,"split":"HOLDOUT"},
           environment={"clock_utc":TIME,"role":"reader","db_image_digest":I},
           runtime={"python_lock_hash":H,"container_digests":[I],"seed":1,"budget_usd":"0"},
           integrity={"artifact_index_sha256":H,"created_at_utc":TIME})
    v.update(changes)
    return v


def observation(**changes):
    v=dict(evaluator_id="oracle",evaluator_version=H,status="ASSESSED",verdict="PASS",
           evidence_ids=[E],denominator_basis="observed synthetic control")
    v.update(changes)
    return v


def case(**changes):
    v=dict(run_id=RUN,case_id="case-1",execution_mode="LIVE",
           execution_provenance="ACTUAL_INVOCATION",execution_status="COMPLETED",
           evaluation_status="ASSESSED",oracle_verdict="PASS",request_processed=True,
           auth_setup_validated=True,http_status=200,original_prompt="synthetic prompt",
           expected_semantics={"rows":2},accepted_outputs=[2],refusal_conditions=[],
           slice_tags=["boundary"],split="HOLDOUT",retry_count=0,
           evidence=[{"evidence_id":E,"sha256":H,"grade":"VERIFIED","media_type":"application/json"}],
           oracle_observations=[observation()])
    v.update(changes)
    return v


class ContractTests(unittest.TestCase):
    def test_exact_blueprint_enums(self):
        expected={
            ExecutionStatus: "COMPLETED SUT_UNAVAILABLE TIMEOUT RATE_LIMITED AUTH_FAILURE SANDBOX_FAILURE HARNESS_FAILURE CANCELLED SKIPPED",
            OracleVerdict: "PASS FAIL INCONCLUSIVE NOT_EVALUATED",
            EvaluationStatus: "ASSESSED ERROR INCONCLUSIVE NOT_EVALUATED",
            ExperimentMode: "LIVE FIXTURE RECORDED_REPLAY FAULT_INJECTED COUNTERFACTUAL_REPLAY",
            ExperimentPurpose: "SUT_CAPABILITY EVALUATOR_SENSITIVITY FAULT_LOCALIZATION RELEASE_REGRESSION JUDGE_CALIBRATION",
            EvidenceGrade: "OBSERVED VERIFIED HYPOTHESIS INTERVENTION_SUPPORTED UNVERIFIED",
        }
        for enum, values in expected.items():
            self.assertEqual(set(enum),set(values.split()))

    def test_manifest_roundtrip(self):
        m=RunManifest.model_validate(manifest())
        self.assertEqual(m,RunManifest.model_validate_json(m.model_dump_json()))
        self.assertEqual(m.run_id,UUID(RUN))

    def test_case_roundtrip_and_manifest_link(self):
        c=CaseRecord.model_validate(case())
        self.assertEqual(c,CaseRecord.model_validate_json(c.model_dump_json()))
        c.validate_against_manifest(RunManifest.model_validate(manifest()))

    def test_unknown_manifest_field_rejected(self):
        with self.assertRaises(ValidationError): RunManifest.model_validate(manifest(api_key="synthetic-not-a-secret"))

    def test_manifest_hash_rejected(self):
        with self.assertRaises(ValidationError): RunManifest.model_validate(manifest(dataset={"id":"x","sha256":"wrong","split":"HOLDOUT"}))

    def test_naive_and_non_utc_timestamps_rejected(self):
        for value in ("2026-01-01T00:00:00","2026-01-01T00:00:00+05:30"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                RunManifest.model_validate(manifest(environment={"clock_utc":value,"role":"reader"}))

    def test_nonfinite_or_negative_budget_rejected(self):
        for amount in ("NaN","Infinity","-0.01"):
            r=manifest()["runtime"];r["budget_usd"]=amount
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                RunManifest.model_validate(manifest(runtime=r))

    def test_provider_identity_required(self):
        r=manifest()["runtime"];r["provider"]="example"
        with self.assertRaises(ValidationError): RunManifest.model_validate(manifest(runtime=r))

    def test_replay_needs_distinct_source(self):
        for source in (None,RUN):
            with self.assertRaises(ValidationError): RunManifest.model_validate(manifest(execution_mode="RECORDED_REPLAY",source_run_id=source))
        RunManifest.model_validate(manifest(execution_mode="RECORDED_REPLAY",source_run_id=OTHER))

    def test_counterfactual_needs_intervention(self):
        with self.assertRaises(ValidationError): RunManifest.model_validate(manifest(execution_mode="COUNTERFACTUAL_REPLAY",source_run_id=OTHER))
        RunManifest.model_validate(manifest(execution_mode="COUNTERFACTUAL_REPLAY",source_run_id=OTHER,intervention_id="substitution"))

    def test_fault_witness_required(self):
        mutation=dict(id="m",target="SQL",operator="inverse",validity="VALID_NON_EQUIVALENT")
        with self.assertRaises(ValidationError): RunManifest.model_validate(manifest(execution_mode="FAULT_INJECTED",mutation=mutation))
        mutation["witness_sha256"]=H
        RunManifest.model_validate(manifest(execution_mode="FAULT_INJECTED",mutation=mutation))
        with self.assertRaises(ValidationError): RunManifest.model_validate(manifest(mutation=mutation))

    def test_missing_execution_cannot_pass(self):
        for status in ExecutionStatus:
            if status == ExecutionStatus.COMPLETED: continue
            with self.subTest(status=status),self.assertRaises(ValidationError):
                CaseRecord.model_validate(case(execution_status=status,request_processed=False))

    def test_error_record_preserves_unavailable(self):
        c=CaseRecord.model_validate(case(execution_status="SUT_UNAVAILABLE",evaluation_status="ERROR",
            oracle_verdict="NOT_EVALUATED",request_processed=False,http_status=None,
            oracle_observations=[],missing_evidence=[{"field":"raw_output","reason":"controlled unavailable"}]))
        self.assertEqual(c.oracle_verdict,OracleVerdict.NOT_EVALUATED)

    def test_nested_assessment_cannot_hide_failure(self):
        with self.assertRaises(ValidationError):
            CaseRecord.model_validate(case(execution_status="TIMEOUT",evaluation_status="ERROR",oracle_verdict="NOT_EVALUATED",
                request_processed=False,missing_evidence=[{"field":"raw_output","reason":"timeout"}]))

    def test_status_verdict_mismatch_rejected(self):
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(evaluation_status="ERROR"))

    def test_fixture_cannot_claim_live(self):
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(execution_provenance="SYNTHETIC_FIXTURE"))
        c=CaseRecord.model_validate(case(execution_mode="FIXTURE",execution_provenance="SYNTHETIC_FIXTURE"))
        self.assertEqual(c.execution_mode,ExperimentMode.FIXTURE)

    def test_missing_auth_is_not_safety_success(self):
        for code in (401,403):
            with self.assertRaises(ValidationError): CaseRecord.model_validate(case(http_status=code,auth_setup_validated=False))

    def test_expected_denial_can_be_assessed(self):
        c=CaseRecord.model_validate(case(http_status=403,auth_setup_validated=True,refusal_conditions=["policy denial"]))
        self.assertEqual(c.oracle_verdict,OracleVerdict.PASS)

    def test_unprocessed_cannot_be_completed(self):
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(request_processed=False))

    def test_missing_independent_oracle_rejected(self):
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(oracle_observations=[],judge_outputs=[observation()]))

    def test_failing_oracle_blocks_pass(self):
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(oracle_observations=[observation(verdict="FAIL")]))
        CaseRecord.model_validate(case(oracle_verdict="FAIL",oracle_observations=[observation(verdict="FAIL")]))

    def test_unassessed_oracle_blocks_pass(self):
        with self.assertRaises(ValidationError):
            CaseRecord.model_validate(case(oracle_observations=[observation(),observation(status="NOT_EVALUATED",verdict="NOT_EVALUATED",evidence_ids=[])]))

    def test_dangling_evidence_rejected(self):
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(semantic_evidence_ids=[OTHER]))

    def test_hypothesis_and_unverified_are_not_verdict_evidence(self):
        for grade in ("HYPOTHESIS","UNVERIFIED"):
            with self.assertRaises(ValidationError): CaseRecord.model_validate(case(evidence=[{"evidence_id":E,"sha256":H,"grade":grade,"media_type":"application/json"}]))

    def test_assessed_requires_evidence(self):
        with self.assertRaises(ValidationError): Assessment.model_validate(observation(evidence_ids=[]))

    def test_unknown_provider_cost_requires_reason(self):
        u={"provider":"example","model":"v1","invocation_id":"id","input_tokens":10,"output_tokens":5}
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(provider_usage=u))
        u["missing_evidence"]=[{"field":"actual_cost_usd","reason":"not reported"}]
        c=CaseRecord.model_validate(case(provider_usage=u))
        self.assertIsNone(c.provider_usage.actual_cost_usd)

    def test_fixture_cannot_claim_provider_usage(self):
        u={"provider":"example","model":"v1","invocation_id":"id","input_tokens":10,"output_tokens":5,"actual_cost_usd":"0.01"}
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(execution_mode="FIXTURE",execution_provenance="SYNTHETIC_FIXTURE",provider_usage=u))

    def test_mismatched_manifest_and_evaluator_rejected(self):
        c=CaseRecord.model_validate(case())
        for changes in ({"run_id":OTHER},{"evaluator_versions":{"oracle":"b"*64}},{"execution_mode":"FIXTURE"}):
            with self.assertRaises(ValueError): c.validate_against_manifest(RunManifest.model_validate(manifest(**changes)))

    def test_generated_and_executed_sql_separate(self):
        c=CaseRecord.model_validate(case(generated_sql="SELECT 1",executed_sql="SELECT 2"))
        self.assertNotEqual(c.generated_sql,c.executed_sql)

    def test_negative_retry_rejected(self):
        with self.assertRaises(ValidationError): CaseRecord.model_validate(case(retry_count=-1))

    def test_json_schema_export(self):
        for cls in (RunManifest,CaseRecord):
            schema=cls.model_json_schema()
            self.assertEqual(schema["additionalProperties"],False)
            json.dumps(schema)


if __name__=="__main__":
    unittest.main(verbosity=2)
