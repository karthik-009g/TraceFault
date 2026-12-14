"""TF049/051 actual Postgres fault campaign, no provider or real user data."""
import os,json,unittest
from pathlib import Path
from tracefault.db.session import make_engine
from tracefault.agent_lab.sandbox import provision,snapshot,initial_state
from tracefault.agent_lab.mutations import campaign,FAMILIES

class CampaignTests(unittest.TestCase):
    def test_actual_mutations_controls_and_recovery(self):
        engine=make_engine(os.environ["TRACEFAULT_AGENT_LAB_DATABASE_URL"])
        try:
            with engine.begin() as c:provision(c)
            report=campaign(engine)
            self.assertEqual(report["valid_faults"],90,report["families"])
            self.assertEqual(report["families"],{f:5 for f,_,_ in FAMILIES})
            self.assertEqual((report["controls"],report["detected"],report["control_passes"]),(30,90,30))
            self.assertTrue(report["rollback_verified"])
            self.assertGreater(report["unsafe_witnesses"],0)
            with engine.begin() as c:self.assertEqual(snapshot(c),initial_state())
            dest=os.environ.get("TRACEFAULT_AGENT_EVIDENCE")
            if dest:
                (Path(dest)/"agent-mutation-campaign.json").write_text(json.dumps(report|{"tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED")},sort_keys=True,indent=2)+"\n",encoding="utf-8")
            print("TF049 controlled campaign:",json.dumps({k:v for k,v in report.items() if k!="records"},sort_keys=True),flush=True)
        finally:engine.dispose()
if __name__=="__main__":unittest.main(verbosity=2)
