"""TF033: execute source-pinned legacy comparator and strict judge evidence controls."""
from hashlib import sha1, sha256
from decimal import Decimal
from importlib.util import spec_from_file_location, module_from_spec
import json
from pathlib import Path
import sys
import unittest
from uuid import uuid4

from tracefault.core.contracts import EvidenceGrade, EvidenceRef
from tracefault.evaluators.registry import Registry, Input
from tracefault.evaluators.baselines import CASE_MEDIA, JUDGE_MEDIA, legacy_plugin, judge_plugin
from tracefault.faults.registry import Domain, digest


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.run_id = uuid4()
        self.case = {"schema_version":"tf-eval-case-v1", "run_id":str(self.run_id),
                     "case_id":"boundary", "prompt":"Prices strictly above fifty",
                     "expected":"SELECT id FROM products WHERE price > 50",
                     "actual":"SELECT id FROM products WHERE price < 50"}
        self.raw = json.dumps(self.case, sort_keys=True).encode()
        self.rubric = digest("rubric-v1")
        self.model = "controlled-model-v1"
        self.version = "controlled-contract-v1"
        self.source = digest("baseline-adapter-test-v1")

    def input(self, *artifacts):
        refs, values = [], {}
        for media, raw in artifacts:
            eid = uuid4()
            refs.append(EvidenceRef(evidence_id=eid, sha256=sha256(raw).hexdigest(),
                                    grade=EvidenceGrade.OBSERVED, media_type=media))
            values[eid] = raw
        return Input(run_id=self.run_id, case_id="boundary", domain=Domain.SQL,
                     execution_status="COMPLETED", evidence=tuple(refs),
                     required_evidence_ids=tuple(values)), values

    def judge(self, backend, **changes):
        response = ({"model":self.model,"choices":[{"finish_reason":"stop","message":
                        {"role":"assistant","content":'{"score":0.95}'}}]} if backend == "GROQ"
                    else {"metric":"SQL Semantic Fidelity","score":0.95,"error":None})
        record = {"schema_version":"tf-judge-record-v1","backend":backend,
                  "backend_version":self.version,"model":self.model,"rubric_sha256":self.rubric,
                  "case_sha256":sha256(self.raw).hexdigest(),"provenance":"CONTROLLED_CONTRACT",
                  "status":"COMPLETED","response":response} | changes
        plugin = judge_plugin(backend=backend, backend_version=self.version, model=self.model,
                              rubric_sha256=self.rubric, implementation_sha256=self.source)
        request, values = self.input((CASE_MEDIA,self.raw),(JUDGE_MEDIA,json.dumps(record).encode()))
        return Registry([plugin]).assess(plugin.spec.evaluator_id, plugin.spec.version, request, values)

    def test_actual_historical_comparator_misses_inverted_operator(self):
        # Exact historical source blob, loaded only in optional comparator CI.
        path = Path(__file__).resolve().parents[2] / "src/askdata_quality/utils/sql_comparator.py"
        data = path.read_bytes()
        blob = sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
        self.assertEqual(blob,"088a1114522930d57f1f324dd985f9046ac2d2ea")
        import sqlparse
        self.assertEqual(sqlparse.__version__, "0.5.3")
        module_spec = spec_from_file_location("_tf_legacy_comparator", path)
        module = module_from_spec(module_spec)
        sys.modules[module_spec.name] = module
        try:
            module_spec.loader.exec_module(module)
            plugin = legacy_plugin(module.compare_sql, implementation_sha256=sha256(data+b"\0sqlparse==0.5.3").hexdigest())
            request, values = self.input((CASE_MEDIA,self.raw))
            result = Registry([plugin]).assess(plugin.spec.evaluator_id, plugin.spec.version, request, values)
        finally:
            sys.modules.pop(module_spec.name, None)
        self.assertEqual((result.status,result.verdict,result.metric),("INCONCLUSIVE","INCONCLUSIVE",Decimal("1.0")))
        self.assertEqual(result.raw_details["threshold_signal"],"ABOVE_OR_EQUAL")
        print("legacy_comparator_inverted_operator_score=1.0 advisory_only=true", flush=True)

    def test_groq_and_deepeval_scores_remain_uncertain(self):
        for backend in ("GROQ","DEEPEVAL"):
            result = self.judge(backend)
            self.assertEqual((result.status,result.verdict,result.metric),
                             ("INCONCLUSIVE","INCONCLUSIVE",Decimal("0.95")))
            self.assertEqual(result.uncertainty,"ADVISORY_ONLY_UNCALIBRATED")

    def test_provider_and_dependency_failures_explicit(self):
        for backend in ("GROQ","DEEPEVAL"):
            for code in ("JUDGE_TIMEOUT","JUDGE_AUTH_FAILURE","JUDGE_RATE_LIMITED",
                         "JUDGE_UNAVAILABLE","JUDGE_DEPENDENCY_MISSING"):
                result = self.judge(backend,status=code,response=None)
                self.assertEqual((result.status,result.verdict,result.error,result.metric),
                                 ("ERROR","NOT_EVALUATED",code,None))

    def test_malformed_wrong_model_truncated_and_duplicate_json_fail_closed(self):
        for change in (
            {"model":"wrong"},
            {"rubric_sha256":"0"*64},
            {"case_sha256":"0"*64},
            {"provenance":"ACTUAL_INVOCATION"},
            {"response":{"model":self.model,"choices":[{"finish_reason":"length","message":{"role":"assistant","content":'{"score":1}'}}]}},
            {"response":{"model":self.model,"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":'{"score":1,"score":0}'}}]}},
            {"response":{"model":self.model,"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":'{"score":1.5}'}}]}},
            {"response":{"model":self.model,"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":'{"score":true}'}}]}},
            {"response":{"model":self.model,"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":'{"score":NaN}'}}]}},
        ):
            result = self.judge("GROQ",**change)
            self.assertEqual((result.status,result.error,result.metric),("ERROR","JUDGE_RESPONSE_INVALID",None))

    def test_deepeval_failed_metric_cannot_be_green(self):
        for response in ({"metric":"SQL Semantic Fidelity","score":1,"error":"failure"},
                         {"metric":"other","score":1,"error":None},
                         {"metric":"SQL Semantic Fidelity","score":"1","error":None}):
            result = self.judge("DEEPEVAL",response=response)
            self.assertEqual((result.status,result.error,result.metric),("ERROR","JUDGE_RESPONSE_INVALID",None))

    def test_judge_version_includes_model_and_rubric(self):
        options = dict(backend="GROQ", backend_version=self.version, model=self.model,
                       rubric_sha256=self.rubric, implementation_sha256=self.source)
        first = judge_plugin(**options)
        for changed in ({"model":"another-model"},{"rubric_sha256":"0"*64},{"backend_version":"v2"}):
            self.assertNotEqual(first.spec.version, judge_plugin(**(options|changed)).spec.version)


if __name__ == "__main__":
    unittest.main(verbosity=2)
