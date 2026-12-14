import json,os,unittest
from hashlib import sha256
from pathlib import Path
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.mutations import campaign
from tracefault.rag_lab.replay import replay

class RagReplayTests(unittest.TestCase):
    def test_replay_and_trace_all_family_representatives(self):
        corpus=build();dest=os.environ.get("TRACEFAULT_RAG_EVIDENCE")
        raw=(Path(dest)/"rag-mutation-campaign.json").read_bytes() if dest else json.dumps(campaign(corpus)).encode()
        pin=sha256(raw).hexdigest()
        report=replay(raw,expected_sha256=pin,corpus=corpus)
        self.assertEqual((report["reproduced_records"],report["traced_runs"]),(120,32))
        self.assertEqual(sum(len(r["spans"]) for r in report["traces"]),96)
        with self.assertRaises(ValueError):replay(raw+b" ",expected_sha256=pin,corpus=corpus)
        changed=json.loads(raw);changed["records"][0]["candidate"]["answer"]="tampered"
        bad=json.dumps(changed).encode()
        with self.assertRaises(ValueError):replay(bad,expected_sha256=sha256(bad).hexdigest(),corpus=corpus)
        if dest:
            (Path(dest)/"rag-replay-traces.json").write_text(json.dumps(report,sort_keys=True,indent=2)+"\n",encoding="utf-8")
        print("TF044 local replay: 120 reproduced records, 32 traced runs, 96 actual spans; provider unverified",flush=True)
if __name__=="__main__":unittest.main(verbosity=2)
