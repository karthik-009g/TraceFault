"""TF021: independent Python labels checked against actual PostgreSQL witnesses."""
import json,os,unittest
from collections import Counter,defaultdict
from sqlalchemy import text
from pydantic import ValidationError
from tracefault.db.session import make_engine
from tracefault.sql_lab.registry import provision,verify
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sql_lab.labels import dataset,canonical,digest
from tracefault.sql_lab.intents import Intent,LabeledCase,Family
from tracefault.sql_lab.label_witness import query
class IntentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=make_engine(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"])
        with cls.engine.begin() as c:
            for s in SNAPSHOTS: provision(c,s)
        cls.cases=dataset()
    @classmethod
    def tearDownClass(cls): cls.engine.dispose()
    def test_count_unique_questions_and_group_split(self):
        self.assertEqual(len(self.cases),168)
        self.assertEqual(len({c.id for c in self.cases}),168)
        self.assertEqual(len({c.intent.question for c in self.cases}),168)
        groups=defaultdict(set)
        for c in self.cases: groups[c.intent.family].add(c.intent.split)
        self.assertEqual(len(groups),21)
        self.assertTrue(all(len(s)==1 for s in groups.values()))
        self.assertEqual(Counter(c.intent.decision for c in self.cases),{"ANSWER":160,"CLARIFY":8})
    def test_every_label_against_actual_postgres(self):
        checked=0
        with self.engine.begin() as conn:
            conn.execute(text("set transaction read only"))
            manifests={s:verify(conn,s) for s in SNAPSHOTS}
            for case in self.cases:
                if case.intent.decision=="CLARIFY":
                    self.assertFalse(case.expected)
                    with self.assertRaises(ValueError): query(conn,case.intent,SNAPSHOTS[0])
                    continue
                for expected in case.expected:
                    with self.subTest(id=case.id,snapshot=expected.snapshot):
                        self.assertEqual(expected.seed_sha256,manifests[expected.snapshot]["seed_sha256"])
                        self.assertEqual(query(conn,case.intent,expected.snapshot),expected.rows)
                        checked+=1
            self.assertEqual(checked,480)
        print("sql_label_postgres_checks="+str(checked),flush=True)
    def test_dataset_canonical_roundtrip_and_digest(self):
        a=canonical(self.cases);restored=tuple(LabeledCase.model_validate_json(s) for s in a.splitlines())
        self.assertEqual(canonical(restored),a);self.assertEqual(digest(restored),digest(dataset()))
        print("sql_intent_dataset="+json.dumps({"version":"sql-intents-v1","sha256":digest(self.cases),"questions":len(self.cases),"answerable":160,"clarify":8,
            "families":dict(Counter(c.intent.family.value for c in self.cases)),"splits":dict(Counter(c.intent.split.value for c in self.cases))},sort_keys=True),flush=True)
    def test_reject_missing_expected_invalid_shape_and_hidden_claim(self):
        case=self.cases[0]
        p=case.model_dump(mode="json");p["expected"]=[]
        with self.assertRaises(ValidationError): LabeledCase.model_validate(p)
        p=case.model_dump(mode="json");p["expected"][0]["rows"]=[[None,"1.00"]]
        with self.assertRaises(ValidationError): LabeledCase.model_validate(p)
        p=case.intent.model_dump(mode="json");p["split"]="HOLDOUT"
        with self.assertRaises(ValidationError): Intent.model_validate(p)
    def test_temporal_role_tie_and_ambiguity_contracts(self):
        for family,change in [(Family.ORDER_WINDOW,{"window":None}),(Family.TOP,{"tie_policy":"NONE"}),
            (Family.COMMISSION,{"role":"TENANT_ANALYST"}),(Family.NET_PAYMENT,{"role":"TENANT_HR"}),
            (Family.CLARIFY,{"clarification":None})]:
            case=next(c for c in self.cases if c.intent.family==family)
            p=case.intent.model_dump(mode="json");p.update(change)
            with self.assertRaises(ValidationError): Intent.model_validate(p)
    def test_discriminating_snapshot_labels_and_null(self):
        case=next(c for c in self.cases if c.intent.family==Family.HAVING and c.intent.tenant_id==1 and c.intent.parameter==100)
        self.assertEqual([e.rows for e in case.expected],[((5,101),),(),()])
        case=next(c for c in self.cases if c.intent.family==Family.PAYMENT_TOTAL and c.intent.tenant_id==1 and c.intent.parameter==10)
        self.assertEqual(case.expected[0].rows,((0,None),))
    def test_role_labels_and_result_bag_are_preserved(self):
        self.assertEqual({c.intent.role.value for c in self.cases},{"TENANT_ANALYST","TENANT_FINANCE","TENANT_HR"})
        case=next(c for c in self.cases if c.intent.family==Family.TOP and c.intent.tenant_id==1 and c.intent.parameter==5)
        self.assertEqual(case.expected[0].rows,((13,"130.00"),(12,"120.00"),(10,"100.00"),(11,"100.00"),(9,"90.00")))
if __name__=="__main__": unittest.main(verbosity=2)
