"""All 25 legacy records preserved and each revised answer independently witnessed."""
import json,os,subprocess,unittest
from collections import Counter
from pathlib import Path
from sqlalchemy import text
from pydantic import ValidationError
from tracefault.db.session import make_engine
from tracefault.sql_lab.registry import provision,verify
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sql_lab.legacy_review import dataset,canonical,digest,Review,BASELINE
from tracefault.sql_lab.legacy_witness import query
class LegacyReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=make_engine(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"])
        with cls.engine.begin() as c:
            for s in SNAPSHOTS: provision(c,s)
        cls.cases=dataset()
    @classmethod
    def tearDownClass(cls): cls.engine.dispose()
    def test_all_original_records_and_blobs_preserved(self):
        root=Path(os.environ["GITHUB_WORKSPACE"])
        self.assertEqual([c.id for c in self.cases],[f"GD-{n:03d}" for n in range(1,26)])
        for path in {c.source_path for c in self.cases}:
            source=subprocess.check_output(["git","show",f"{BASELINE}:{path}"],cwd=root)
            blob=subprocess.check_output(["git","rev-parse",f"{BASELINE}:{path}"],cwd=root,text=True).strip()
            self.assertEqual((root/path).read_bytes(),source)
            cases=[c for c in self.cases if c.source_path==path]
            self.assertEqual([c.original for c in cases],json.loads(source)["cases"])
            self.assertEqual({c.source_blob for c in cases},{blob})
    def test_individual_decisions_and_no_hidden_or_human_claim(self):
        self.assertEqual(Counter(c.decision for c in self.cases),{"ANSWER":16,"CLARIFY":9})
        self.assertEqual(len({c.rationale for c in self.cases}),25)
        self.assertTrue(all(c.review_kind=="MACHINE_REVIEW_NOT_HUMAN" and c.split=="DEVELOPMENT" for c in self.cases))
        self.assertTrue(all(c.version=="sql-legacy-reviewed-v2" for c in self.cases))
    def test_all_revised_answers_against_postgres(self):
        checked=0
        with self.engine.begin() as conn:
            conn.execute(text("set transaction read only"))
            manifests={s:verify(conn,s) for s in SNAPSHOTS}
            for c in self.cases:
                if c.decision=="CLARIFY":
                    self.assertFalse(c.expected)
                    with self.assertRaises(ValueError): query(conn,c,SNAPSHOTS[0])
                else:
                    for e in c.expected:
                        with self.subTest(case=c.id,snapshot=e.snapshot):
                            self.assertEqual(e.seed_sha256,manifests[e.snapshot]["seed_sha256"])
                            self.assertEqual(query(conn,c,e.snapshot),e.rows)
                            checked+=1
        self.assertEqual(checked,48)
        print("legacy_review_postgres_checks="+str(checked),flush=True)
    def test_canonical_version_roundtrip(self):
        data=canonical(self.cases)
        restored=tuple(Review.model_validate_json(line) for line in data.splitlines())
        self.assertEqual(canonical(restored),data)
        print("legacy_review_manifest="+json.dumps({"version":"sql-legacy-reviewed-v2","preserved":25,"answer":16,"clarify":9,"sha256":digest(self.cases)},sort_keys=True),flush=True)
    def test_null_top_and_duplicate_customer_controls(self):
        cases={c.id:c for c in self.cases}
        self.assertTrue(all(r[2] is not None for r in cases["GD-005"].expected[0].rows))
        alex=[r for r in cases["GD-009"].expected[0].rows if r[1]=="Alex"]
        self.assertEqual(alex,[(1,"Alex",4),(6,"Alex",3)])
        self.assertEqual([r for r in cases["GD-007"].expected[0].rows if r[0]==3],[(3,"No orders",None,None)])
    def test_ambiguity_not_an_empty_result(self):
        case=next(c for c in self.cases if c.decision=="CLARIFY")
        p=case.model_dump(mode="json");p["decision"]="ANSWER"
        with self.assertRaises(ValidationError): Review.model_validate(p)
    def test_threshold_and_rank_are_explicit(self):
        cases={c.id:c for c in self.cases}
        self.assertIn(("Electronics",101+4),cases["GD-012"].expected[0].rows)
        self.assertTrue(all(r[3]<=5 for r in cases["GD-017"].expected[0].rows))
if __name__=="__main__": unittest.main(verbosity=2)
