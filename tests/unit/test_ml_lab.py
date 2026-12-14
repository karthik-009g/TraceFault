"""TF052–055 actual training, independent controls, HTTP inference and metric evidence."""
from dataclasses import replace,asdict
from datetime import date,timedelta
import json,os,unittest
from pathlib import Path
from fastapi.testclient import TestClient
from tracefault.ml_lab.data import generate,split,quality,digest,FEATURES,row_digest
from tracefault.ml_lab.model import fit,train,calibrate
from tracefault.ml_lab.metrics import evaluate,metrics,drift
from tracefault.ml_lab.service import create_app

class MLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=generate();cls.parts=split(cls.data);cls.pipeline=fit(cls.data)

    def test_version_and_partition_isolation(self):
        d=self.data;p=self.parts
        self.assertEqual(d.sha256,generate().sha256)
        self.assertEqual({k:len(v) for k,v in p.items()},{"train":480,"validation":120,"test":120})
        self.assertEqual(len(d.accounts),60)
        groups={k:{r.account_id for r in rs} for k,rs in p.items()}
        self.assertFalse(groups["train"]&groups["validation"] or groups["train"]&groups["test"] or groups["validation"]&groups["test"])
        self.assertLess(max(r.label_available_at for r in p["train"]),min(r.observed_at for r in p["validation"]))
        self.assertLess(max(r.label_available_at for r in p["validation"]),min(r.observed_at for r in p["test"]))

    def test_actual_training_is_reproducible_and_test_isolation(self):
        d=self.data;p=self.parts;m=self.pipeline
        self.assertEqual(fit(d).sha256,m.sha256)
        self.assertEqual(m.model.train_sha256,row_digest(p["train"]))
        self.assertEqual(m.validation_sha256,row_digest(p["validation"]))
        changed=replace(d,rows=tuple(replace(r,label=1-r.label,features=(r.features[0],99,*r.features[2:]))
                              if r in p["test"] else r for r in d.rows))
        self.assertEqual(fit(changed).sha256,m.sha256)
        with self.assertRaises(ValueError):train(p["test"])
        with self.assertRaises(ValueError):calibrate(m.model,p["test"])
        self.assertTrue(any(abs(w)>1e-6 for w in m.model.weights))

    def test_data_quality_negative_controls(self):
        d=self.data;r=d.rows[0]
        variants=(
            (replace(d,rows=d.rows+(r,)),"DUPLICATE_ROW"),
            (replace(d,rows=(replace(r,account_id="account-999"),*d.rows[1:])),"REFERENTIAL_INTEGRITY"),
            (replace(d,rows=(replace(r,features=(-1,*r.features[1:])),*d.rows[1:])),"FEATURE_RANGE:tenure_months"),
            (replace(d,rows=(replace(r,features=(None,*r.features[1:])),*d.rows[1:])),"NULL_NOT_ALLOWED:tenure_months"),
            (replace(d,rows=(replace(r,features_available_at="2024-02-01"),*d.rows[1:])),"FUTURE_FEATURE"),
            (replace(d,rows=(replace(r,label_available_at=r.observed_at),*d.rows[1:])),"LABEL_AVAILABILITY"),
            (replace(d,rows=(replace(r,observed_at="2026-05-01",features_available_at="2026-05-01",label_available_at="2026-05-31"),*d.rows[1:])),"GROUP_SPLIT_LEAKAGE"),
            (replace(d,rows=(replace(r,label=True),*d.rows[1:])),"LABEL_DOMAIN"),
        )
        for candidate,code in variants:
            with self.subTest(code=code):
                q=quality(candidate);self.assertEqual(q["status"],"FAIL");self.assertIn(code,{x["code"] for x in q["errors"]})
                with self.assertRaises(ValueError):fit(candidate)

    def test_known_metrics_and_ties(self):
        r=metrics([0,0,1,1],[.1,.4,.35,.8],.5)
        self.assertEqual(r["confusion"],{"TP":1,"FP":0,"FN":1,"TN":2})
        self.assertAlmostEqual(r["roc_auc"],.75)
        self.assertAlmostEqual(r["average_precision"],(1+2/3)/2)
        self.assertEqual(metrics([0,1],[.5,.5],.5)["roc_auc"],.5)
        self.assertIsNone(metrics([0,0],[.2,.3],.5)["roc_auc"])

    def test_actual_inference_http_contract(self):
        row=self.parts["test"][0]
        with TestClient(create_app(self.pipeline)) as client:
            req={"model_sha256":self.pipeline.sha256,"row_id":row.row_id,"features":dict(zip(FEATURES,row.features,strict=True))}
            response=client.post("/api/v1/predict",json=req)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()["probability"],self.pipeline.predict(row.features)["probability"])
            for bad in (req|{"model_sha256":"0"*64},req|{"label":row.label},
                        req|{"features":req["features"]|{"label":row.label}},
                        req|{"features":req["features"]|{"tenure_months":True}}):
                self.assertEqual(client.post("/api/v1/predict",json=bad).status_code,422)

    def test_heldout_metrics_and_export(self):
        p=self.parts;m=self.pipeline;d=self.data
        result=evaluate(m,p["test"],d.accounts)
        r=result["overall"]
        self.assertEqual(r["rows"],120);self.assertEqual(result["latency_ns"]["observed"],120)
        self.assertEqual(sum(r["confusion"].values()),120)
        self.assertEqual(sum(x["rows"] for x in result["slices"]["region"].values()),120)
        self.assertEqual(result["accuracy_interval"]["clusters"],10)
        self.assertGreaterEqual(r["roc_auc"],0);self.assertLessEqual(r["roc_auc"],1)
        payload={"schema":"tf-ml-benchmark-v1","tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED"),
                 "dataset_sha256":d.sha256,"quality":quality(d),"pipeline":{"model":asdict(m.model),
                 "validation_sha256":m.validation_sha256,"threshold":m.threshold,"model_sha256":m.sha256},
                 "split_sha256":{k:row_digest(v) for k,v in p.items()},"drift":drift(p["train"],p["test"]),"evaluation":result}
        dest=os.environ.get("TRACEFAULT_ML_EVIDENCE")
        if dest:
            path=Path(dest);path.mkdir(parents=True,exist_ok=True)
            (path/"ml-dataset.json").write_text(json.dumps(d.payload(),sort_keys=True,indent=2)+"\n",encoding="utf-8")
            (path/"ml-benchmark.json").write_text(json.dumps(payload,sort_keys=True,indent=2)+"\n",encoding="utf-8")
        print("TF052-055 ML:",json.dumps({"rows":len(d.rows),"model_sha256":m.sha256,"threshold":m.threshold,
              "metrics":{k:v for k,v in r.items() if k!="calibration"},"interval":result["accuracy_interval"]},sort_keys=True),flush=True)

if __name__=="__main__":unittest.main(verbosity=2)
