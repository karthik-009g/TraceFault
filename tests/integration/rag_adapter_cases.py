"""Actual platform lease, RAG reference trace and external loopback HTTP receipts."""
from datetime import date
import json
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.reference import Query,Reference
from tracefault.rag_lab.adapters import ReferenceAdapter,ExternalAdapter
from tracefault.rag_lab.corpus import digest
from tracefault.sut.gateway import LiveGateway
from tracefault.sut.runner import execute
from tracefault.traces.capture import Capture
from tracefault.execution.integrity import live_receipt

def verify_rag(test):
    corpus=build()
    q=Query("refund-window","standard",date(2026,12,11),"Refund request window")
    def schedule(key,adapter):
        return test.scheduled(key,q.prompt(),adapter,domain="RAG",
            environment_override={"retrieval_corpus_hash":corpus.sha256})
    f,lease,req=schedule("rag-reference","rag-reference")
    cap=Capture(f.p,f.m.run_id,req.dataset_case_id)
    try:
        a=ReferenceAdapter(Reference(corpus),LiveGateway(test.platform,lease),capture=cap)
        result=execute(a,f.m,req,cap)
        test.assertEqual(result.status,"COMPLETED",result)
        out=result.observation.output
        test.assertEqual(out["answer"],"Requests close after 21 calendar days.")
        test.assertIsNone(result.observation.http_status)
        stages=[s.stage.value for s in cap.records()]
        test.assertIn("RETRIEVE",stages);test.assertIn("GENERATE",stages)
        with test.platform.connect() as c:
            test.assertTrue(live_receipt(c,f.p,f.m.run_id,req.dataset_case_id,out,None))
    finally: cap.close()
    f,lease,req=schedule("rag-external","rag-external")
    external={"schema":"tf-rag-external-v1","corpus_sha256":corpus.sha256,
              "query_sha256":digest(q.prompt()),"ranked":[],"outcome":"ANSWER","answer":"Unsupported answer","citations":[]}
    test.server.response=(200,json.dumps(external).encode())
    a=ExternalAdapter(LiveGateway(test.platform,lease),corpus_sha256=corpus.sha256,base_url=test.url,
                      bearer_token="synthetic-token",authorized_test=True,loopback_contract_test=True)
    result=test.run_adapter(f,req,a)
    test.assertEqual(result.status,"COMPLETED",result)
    out=result.observation.output
    test.assertEqual(out["answer"],"Unsupported answer")
    test.assertEqual(out["provider_invocation"],"UNVERIFIED")
    test.assertEqual(test.server.calls[-1],("/api/v1/rag/query","Bearer synthetic-token",
                     {"query":q.prompt(),"corpus_sha256":corpus.sha256}))
    with test.platform.connect() as c:
        test.assertTrue(live_receipt(c,f.p,f.m.run_id,req.dataset_case_id,out,200))
    for code,status in ((401,"AUTH_FAILURE"),(429,"RATE_LIMITED"),(503,"SUT_UNAVAILABLE")):
        f,lease,req=schedule("rag-failure-"+str(code),"rag-external")
        test.server.response=(code,b"{}")
        a=ExternalAdapter(LiveGateway(test.platform,lease),corpus_sha256=corpus.sha256,base_url=test.url,
                          bearer_token="synthetic-token",authorized_test=True,loopback_contract_test=True)
        result=test.run_adapter(f,req,a)
        test.assertEqual(result.status,status,result)
        test.assertIsNone(result.observation)
    print("TF039 actual reference trace and durable loopback receipt verified; external provider unverified",flush=True)
