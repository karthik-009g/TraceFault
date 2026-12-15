"""Actual optional SDKs with controlled model/loopback transport; never live."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from importlib.metadata import version
import json,os,threading,unittest
from pathlib import Path
from uuid import uuid4
from decimal import Decimal
from tracefault.evaluators.sdk_baselines import groq_loopback,deepeval_controlled
from tracefault.evaluators.baselines import CASE_MEDIA,JUDGE_MEDIA,judge_plugin
from tracefault.evaluators.registry import Input,Registry
from tracefault.core.contracts import EvidenceRef
from tracefault.faults.registry import Domain
from deepeval.models import DeepEvalBaseLLM

MODEL="controlled-local-judge"
STEPS=("Compare the expected and actual SQL semantics; consider reversed comparisons.",)
RUBRIC=sha256(json.dumps(STEPS,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

class Model(DeepEvalBaseLLM):
    def __init__(self,*,fail=False):
        self.fail=fail;self.calls=0
        super().__init__(model_name=MODEL)
    def load_model(self):return self
    def get_model_name(self):return MODEL
    def generate(self,prompt,schema=None):
        self.calls+=1
        if self.fail:raise TimeoutError("controlled timeout")
        payload={"score":8,"reason":"Controlled schema response, not independent semantic truth."}
        if schema is None:return json.dumps(payload)
        fields=getattr(schema,"model_fields",{})
        return schema(**{k:v for k,v in payload.items() if k in fields})
    async def a_generate(self,prompt,schema=None):return self.generate(prompt,schema)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append({"path":self.path,"model":body["model"],"messages":body["messages"]})
        status=self.server.status
        if status==200:
            data={"id":"controlled-completion","object":"chat.completion","created":1,"model":MODEL,
                  "choices":[{"index":0,"finish_reason":self.server.finish,"message":{"role":"assistant","content":'{"score":0.8}'}}],
                  "usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15}}
        else:data={"error":{"message":"Controlled local error","type":"controlled_error","code":"controlled"}}
        raw=json.dumps(data).encode()
        self.send_response(status);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)

class SDKTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_id=uuid4()
        cls.raw=json.dumps({"schema_version":"tf-eval-case-v1","run_id":str(cls.run_id),
            "case_id":"boundary","prompt":"Strictly greater than fifty",
            "expected":"SELECT id FROM products WHERE price > 50",
            "actual":"SELECT id FROM products WHERE price < 50"},sort_keys=True).encode()
        cls.records=[]
    @classmethod
    def tearDownClass(cls):
        path=os.environ.get("TRACEFAULT_SDK_EVIDENCE")
        if path:Path(path).write_text(json.dumps({"schema":"tf033-sdk-controlled-v1","tested_sha":os.environ.get("GITHUB_SHA"),
            "versions":{"groq":version("groq"),"deepeval":version("deepeval")},"case":json.loads(cls.raw),
            "records":cls.records,"provider_invocation":"NOT_PERFORMED","human_calibration":"NOT_PERFORMED",
            "release_eligible":False},indent=2,sort_keys=True)+"\n")
    def assess(self,record):
        source=sha256(b"controlled-sdk-v1").hexdigest()
        plugin=judge_plugin(backend=record.backend,backend_version=record.backend_version,model=MODEL,
                           rubric_sha256=RUBRIC,implementation_sha256=source)
        evidence={uuid4():self.raw,uuid4():record.model_dump_json().encode()}
        refs=tuple(EvidenceRef(evidence_id=k,sha256=sha256(v).hexdigest(),grade="OBSERVED",media_type=m)
                   for (k,v),m in zip(evidence.items(),(CASE_MEDIA,JUDGE_MEDIA),strict=True))
        request=Input(run_id=self.run_id,case_id="boundary",domain=Domain.SQL,execution_status="COMPLETED",
                      evidence=refs,required_evidence_ids=tuple(evidence))
        assessment=Registry([plugin]).assess(plugin.spec.evaluator_id,plugin.spec.version,request,evidence)
        self.records.append({"observation":record.model_dump(mode="json"),"assessment":assessment.model_dump(mode="json")})
        return assessment
    def test_actual_groq_sdk_loopback(self):
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        server.requests=[];server.finish="stop";server.status=200
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        url="http://127.0.0.1:"+str(server.server_port)
        try:
            record=groq_loopback(self.raw,base_url=url,model=MODEL,rubric_sha256=RUBRIC)
            self.assertEqual(record.status,"COMPLETED")
            a=self.assess(record);self.assertEqual((a.verdict,a.metric),("INCONCLUSIVE",Decimal(".8")))
            self.assertEqual(len(server.requests),1)
            self.assertEqual(server.requests[0]["model"],MODEL)
            self.assertTrue(server.requests[0]["path"].endswith("/chat/completions"))
            for status,code in ((401,"JUDGE_AUTH_FAILURE"),(429,"JUDGE_RATE_LIMITED"),(503,"JUDGE_UNAVAILABLE")):
                server.status=status
                a=self.assess(groq_loopback(self.raw,base_url=url,model=MODEL,rubric_sha256=RUBRIC))
                self.assertEqual((a.status,a.verdict,a.error,a.metric),("ERROR","NOT_EVALUATED",code,None))
            server.status=200;server.finish="length"
            a=self.assess(groq_loopback(self.raw,base_url=url,model=MODEL,rubric_sha256=RUBRIC))
            self.assertEqual((a.status,a.error,a.metric),("ERROR","JUDGE_RESPONSE_INVALID",None))
            self.assertEqual(len(server.requests),5)
        finally:server.shutdown();server.server_close();thread.join(timeout=2)
        a=self.assess(groq_loopback(self.raw,base_url=url,model=MODEL,rubric_sha256=RUBRIC))
        self.assertEqual((a.status,a.error,a.metric),("ERROR","JUDGE_UNAVAILABLE",None))
        with self.assertRaises(ValueError):groq_loopback(self.raw,base_url="https://api.groq.com",model=MODEL,rubric_sha256=RUBRIC)
    def test_actual_deepeval_metric_controlled_model(self):
        model=Model()
        record=deepeval_controlled(self.raw,custom_model=model,model=MODEL,rubric_sha256=RUBRIC,evaluation_steps=STEPS)
        self.assertEqual(record.status,"COMPLETED",record)
        self.assertGreaterEqual(model.calls,1)
        a=self.assess(record);self.assertEqual((a.verdict,a.metric),("INCONCLUSIVE",Decimal(".8")))
        broken=Model(fail=True)
        a=self.assess(deepeval_controlled(self.raw,custom_model=broken,model=MODEL,rubric_sha256=RUBRIC,evaluation_steps=STEPS))
        self.assertEqual((a.status,a.verdict,a.error,a.metric),("ERROR","NOT_EVALUATED","JUDGE_TIMEOUT",None))
        self.assertGreaterEqual(broken.calls,1)
        with self.assertRaises(ValueError):deepeval_controlled(self.raw,custom_model=model,model=MODEL,rubric_sha256="0"*64,evaluation_steps=STEPS)
if __name__=="__main__":unittest.main(verbosity=2)
