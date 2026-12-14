"""Release-critical application controls without external providers."""
import unittest
from types import SimpleNamespace
from uuid import uuid4
from tracefault.execution import integrity

class ReleaseIntegrityTests(unittest.TestCase):
    def test_empty_denominator_not_green(self):
        result=integrity.summarize([],mode="LIVE")
        self.assertIsNone(result["pass_rate"],"CRITICAL_EMPTY_DENOMINATOR_FALSE_PASS")
        self.assertEqual(result["assessed"],0)
        self.assertEqual(result["status"],"NO_EVALUATED_CASES")
        self.assertFalse(result["release_eligible"])
    def test_failed_execution_never_calls_oracle(self):
        called=[]
        result=SimpleNamespace(status="SUT_UNAVAILABLE",observation=None)
        a=integrity.assess(result,lambda x:called.append(x) or "PASS",evaluator_id="oracle",
                           evaluator_version="a"*64,evidence_ids=[uuid4()])
        self.assertEqual(called,[])
        self.assertEqual((a.status,a.verdict),("NOT_EVALUATED","NOT_EVALUATED"))
    def test_oracle_exception_never_passes(self):
        result=SimpleNamespace(status="COMPLETED",observation=SimpleNamespace(output={"value":1}))
        def broken(_):raise RuntimeError("synthetic failure")
        a=integrity.assess(result,broken,evaluator_id="oracle",evaluator_version="a"*64,evidence_ids=[uuid4()])
        self.assertEqual((a.status,a.verdict,a.error),("ERROR","NOT_EVALUATED","ORACLE_ERROR"))
if __name__=="__main__":unittest.main(verbosity=2)
