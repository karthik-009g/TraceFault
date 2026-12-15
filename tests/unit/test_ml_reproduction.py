"""TF052–054 serialized model, actual ASGI inference and quality controls."""
import json,os,unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from fastapi.testclient import TestClient
from tracefault.ml_lab.data import generate,split,quality,FEATURES,canonical
from tracefault.ml_lab.model import fit
from tracefault.ml_lab.artifact import export,load
from tracefault.ml_lab.service import create_app

class ReproductionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=generate();cls.parts=split(cls.data);cls.pipeline=fit(cls.data)
        cls.raw=export(cls.pipeline);cls.pin=sha256(cls.raw).hexdigest()
    def test_reload_all_heldout_http_predictions(self):
        p=load(self.raw,expected_sha256=self.pin,expected_pipeline_sha256=self.pipeline.sha256)
        self.assertEqual(export(p),self.raw)
        records=[]
        with TestClient(create_app(p)) as client:
            for r in self.parts["test"]:
                req={"row_id":r.row_id,"model_sha256":p.sha256,"features":dict(reversed(list(zip(FEATURES,r.features))))}
                response=client.post("/api/v1/predict",json=req)
                self.assertEqual(response.status_code,200)
                o=response.json();self.assertEqual(o["row_id"],r.row_id)
                self.assertEqual({k:o[k] for k in p.predict(r.features)},self.pipeline.predict(r.features))
                records.append({"request":req,"response":o,"http_status":response.status_code})
        dest=os.environ.get("TRACEFAULT_ML_EVIDENCE")
        if dest:
            d=Path(dest);(d/"ml-inference-artifact.json").write_bytes(self.raw)
            (d/"ml-http-replay.json").write_text(json.dumps({"tested_sha":os.environ.get("GITHUB_SHA"),"artifact_sha256":self.pin,"records":records,
                "scope":"IN_PROCESS_ASGI_PUBLIC_SYNTHETIC_TEST","release_eligible":False},indent=2,sort_keys=True)+"\n")
    def test_reject_tamper_and_malformed_artifacts(self):
        for raw,pin in ((self.raw+b" ",self.pin),(self.raw,"0"*64)):
            with self.assertRaises(ValueError):load(raw,expected_sha256=pin,expected_pipeline_sha256=self.pipeline.sha256)
        mutations=(lambda x:x["model"].update(scales=[0]*5),lambda x:x["model"].update(epochs=True),
            lambda x:x.update(threshold=.123),lambda x:x["model"].update(train_sha256="fake"),
            lambda x:x["model"].update(extra=1),lambda x:x["model"].update(weights=[1]*5))
        for mutate in mutations:
            o=json.loads(self.raw);mutate(o);raw=canonical(o)
            with self.assertRaises(ValueError):load(raw,expected_sha256=sha256(raw).hexdigest(),expected_pipeline_sha256=self.pipeline.sha256)
        raw=b'{"schema":"a","schema":"b"}'
        with self.assertRaises(ValueError):load(raw,expected_sha256=sha256(raw).hexdigest(),expected_pipeline_sha256=self.pipeline.sha256)
    def test_quality_and_contamination_controls(self):
        d=self.data;r=d.rows[0];a=d.accounts[0]
        def changed(**kw):return replace(d,rows=(replace(r,**kw),*d.rows[1:]))
        variants=(
            ("duplicate_account",replace(d,accounts=d.accounts+(a,)),"DUPLICATE_ACCOUNT"),
            ("join_identity",changed(row_id="account-002-99"),"JOIN_IDENTITY"),
            ("duplicate_observation",replace(d,rows=d.rows+(replace(r,row_id="account-001-99"),)),"DUPLICATE_ACCOUNT_OBSERVATION"),
            ("invalid_category",replace(d,accounts=(replace(a,region="unknown"),*d.accounts[1:])),"ACCOUNT_CATEGORY"),
            ("wrong_version",replace(d,version="unknown"),"VERSION"),
            ("wrong_date",changed(observed_at="2024-99-99"),"DATE_SCHEMA"),
            ("nonfinite",changed(features=(float("inf"),*r.features[1:])),"FEATURE_TYPE:tenure_months"),
            ("shape",changed(features=r.features[:-1]),"FEATURE_SCHEMA"),
            ("null_rate",replace(d,rows=tuple(replace(x,features=(x.features[0],None,*x.features[2:])) for x in d.rows)),"NULL_RATE:monthly_sessions"),
            ("boundary_label",changed(observed_at="2024-12-20",features_available_at="2024-12-20",label_available_at="2025-01-19"),"TEMPORAL_LABEL_LEAKAGE"),
            ("wrong_join_type",changed(account_id=[]),"REFERENTIAL_INTEGRITY"),
            ("wrong_date_type",changed(observed_at=[]),"DATE_SCHEMA"),
            ("invalid_label_type",changed(label=[]),"LABEL_DOMAIN"))
        out=[]
        for name,candidate,code in variants:
            with self.subTest(name=name):
                report=quality(candidate)
                self.assertEqual(report["status"],"FAIL")
                self.assertIn(code,{x["code"] for x in report["errors"]})
                with self.assertRaises(ValueError):fit(candidate)
                out.append({"name":name,"expected_code":code,"errors":report["errors"],"training_rejected":True})
        dest=os.environ.get("TRACEFAULT_ML_EVIDENCE")
        if dest:Path(dest,"ml-quality-controls.json").write_text(json.dumps({"tested_sha":os.environ.get("GITHUB_SHA"),"records":out,
            "scope":"CONTROLLED_SYNTHETIC_DATA_QUALITY"},sort_keys=True,indent=2)+"\n")
if __name__=="__main__":unittest.main(verbosity=2)
