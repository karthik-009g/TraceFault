"""TF039 adapters. External reported evidence is not verified retrieval or provider usage."""
import json
import math
from urllib.parse import urlsplit
import httpx
from tracefault.core.contracts import ExperimentMode, MissingEvidence
from tracefault.rag_lab.reference import Query
from tracefault.rag_lab.corpus import digest
from tracefault.sut.runner import Adapter
from tracefault.sut.contracts import AdapterFailure, Observation

def _query(manifest,request,corpus_sha256):
    try:
        q=Query.parse(request.prompt)
        if request.parameters or manifest.environment.retrieval_corpus_hash!=corpus_sha256 or manifest.runtime.provider is not None:
            raise ValueError()
        return q
    except (TypeError,ValueError) as exc:
        raise AdapterFailure("HARNESS_FAILURE","REQUEST_INVALID") from exc

class ReferenceAdapter(Adapter):
    modes=frozenset({ExperimentMode.LIVE})
    def __init__(self,reference,gateway,*,capture=None):
        super().__init__("rag-reference","v1")
        self.reference,self.gateway,self.capture=reference,gateway,capture
    def prepare(self,manifest,request):
        if self.capture is not None and (str(self.capture.project_id),self.capture.run_id,self.capture.dataset_case_id)!=(manifest.project_id,manifest.run_id,request.dataset_case_id):
            raise AdapterFailure("HARNESS_FAILURE","REQUEST_INVALID")
        return _query(manifest,request,self.reference.corpus_hash)
    def invoke(self,state,manifest,request):
        def call():
            output=self.reference.run(state,capture=self.capture)
            return None,json.dumps({"output":output},allow_nan=False,separators=(",",":")).encode()
        return self.gateway.invoke(manifest,request,call)
    def observe(self,state,response,manifest,request):
        status,data,usage=response
        if status is not None or usage is not None:
            raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID")
        return Observation(output=json.loads(data)["output"])
    def cleanup(self,state,manifest,request): pass
    def confirm(self,manifest,request,observation):
        self.gateway.confirm(manifest,request,observation)

def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result: raise ValueError("duplicate response key")
        result[k]=v
    return result

def _sha(v):
    return type(v) is str and len(v)==64 and all(c in "0123456789abcdef" for c in v)

def parse_response(data,q,corpus_hash,kind):
    # Validate shape and request lineage, not semantic correctness. Wrong
    # citations/claims with valid shape must remain observable for evaluation.
    try:
        obj=json.loads(data,object_pairs_hook=_unique,parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        if set(obj)!={"schema","corpus_sha256","query_sha256","ranked","outcome","answer","citations"} or obj["schema"]!="tf-rag-external-v1":
            raise ValueError()
        if obj["corpus_sha256"]!=corpus_hash or obj["query_sha256"]!=digest(q.prompt()):
            raise ValueError()
        ranked=obj["ranked"]
        if type(ranked) is not list or len(ranked)>q.k: raise ValueError()
        seen=set()
        for i,r in enumerate(ranked,1):
            if (type(r) is not dict or set(r)!={"rank","revision_id","document_sha256","score"} or
                type(r["rank"]) is not int or r["rank"]!=i or type(r["revision_id"]) is not str or
                not 0<len(r["revision_id"])<=160 or r["revision_id"] in seen or not _sha(r["document_sha256"]) or
                type(r["score"]) not in (int,float) or not math.isfinite(r["score"])):
                raise ValueError()
            seen.add(r["revision_id"])
        citations=obj["citations"]
        if type(citations) is not list or len(citations)>30: raise ValueError()
        for c in citations:
            if (type(c) is not dict or set(c)!={"revision_id","document_sha256","start","end","quote"} or
                type(c["revision_id"]) is not str or not 0<len(c["revision_id"])<=160 or not _sha(c["document_sha256"]) or
                type(c["start"]) is not int or type(c["end"]) is not int or not 0<=c["start"]<c["end"]<=16384 or
                type(c["quote"]) is not str or not 0<len(c["quote"])<=16384):
                raise ValueError()
        if obj["outcome"]=="ANSWER":
            if type(obj["answer"]) is not str or not 0<len(obj["answer"])<=16384: raise ValueError()
        elif obj["outcome"]=="ABSTAIN":
            if obj["answer"] is not None or citations: raise ValueError()
        else: raise ValueError()
        return obj | {"target_kind":kind,"external_integration":"INTEGRATION_NOT_VERIFIED",
                      "ranked_evidence":"EXTERNAL_REPORTED_UNVERIFIED","provider_invocation":"UNVERIFIED"}
    except (ValueError,TypeError,KeyError,OverflowError,AttributeError) as exc:
        raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID") from exc

class ExternalAdapter(Adapter):
    modes=frozenset({ExperimentMode.LIVE})
    def __init__(self,gateway,*,corpus_sha256,base_url=None,bearer_token=None,
                 authorized_test=False,loopback_contract_test=False,timeout=5,max_bytes=1048576):
        super().__init__("rag-external","v1")
        if not _sha(corpus_sha256) or type(authorized_test) is not bool or type(loopback_contract_test) is not bool:
            raise ValueError("explicit corpus and authorization required")
        if type(timeout) not in (int,float) or not 0<timeout<=30 or type(max_bytes) is not int or not 1<=max_bytes<=1048576:
            raise ValueError("invalid bounds")
        self.gateway,self.corpus_hash,self.timeout,self.max_bytes=gateway,corpus_sha256,timeout,max_bytes
        self.endpoint=self._token=None
        self.kind="CONTROLLED_CONTRACT_SIMULATOR" if loopback_contract_test else "AUTHORIZED_EXTERNAL_TARGET"
        if not authorized_test or not base_url or not bearer_token: return
        u=urlsplit(base_url)
        if u.username or u.password or u.query or u.fragment or u.path not in ("","/") or not u.hostname:
            raise ValueError("base origin required")
        if loopback_contract_test:
            if u.hostname not in ("127.0.0.1","::1") or u.scheme!="http": raise ValueError("loopback only")
        elif u.scheme!="https" or u.hostname in ("127.0.0.1","::1","localhost"):
            raise ValueError("authorized HTTPS test origin required")
        if type(bearer_token) is not str or not bearer_token.strip() or any(c.isspace() for c in bearer_token):
            raise ValueError("invalid token")
        self.endpoint=base_url.rstrip("/")+"/api/v1/rag/query"
        self._token=bearer_token
    def prepare(self,manifest,request):
        if self.endpoint is None: raise AdapterFailure("SUT_UNAVAILABLE","CONNECTION_FAILED")
        q=_query(manifest,request,self.corpus_hash)
        client=httpx.Client(timeout=self.timeout,trust_env=False,follow_redirects=False,
                            headers={"Authorization":"Bearer "+self._token})
        return q,client
    def invoke(self,state,manifest,request):
        q,client=state
        def call():
            try:
                with client.stream("POST",self.endpoint,json={"query":q.prompt(),"corpus_sha256":self.corpus_hash}) as response:
                    status=response.status_code
                    if status in (401,403): raise AdapterFailure("AUTH_FAILURE","AUTH_FAILED")
                    if status==429: raise AdapterFailure("RATE_LIMITED","RATE_LIMITED")
                    if not 200<=status<300: raise AdapterFailure("SUT_UNAVAILABLE","HTTP_REJECTED")
                    data=bytearray()
                    for chunk in response.iter_bytes():
                        if len(data)+len(chunk)>self.max_bytes: raise AdapterFailure("HARNESS_FAILURE","RESPONSE_TOO_LARGE")
                        data.extend(chunk)
                    output=parse_response(bytes(data),q,self.corpus_hash,self.kind)
                    return status,json.dumps({"output":output},allow_nan=False,separators=(",",":")).encode()
            except httpx.TimeoutException as exc: raise AdapterFailure("TIMEOUT","TIMEOUT") from exc
            except httpx.HTTPError as exc: raise AdapterFailure("SUT_UNAVAILABLE","CONNECTION_FAILED") from exc
        return self.gateway.invoke(manifest,request,call)
    def observe(self,state,response,manifest,request):
        status,data,usage=response
        if usage is not None: raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID")
        return Observation(output=json.loads(data)["output"],http_status=status,
            missing_evidence=tuple(MissingEvidence(field=f,reason="external reported output only") for f in
                ("actual_ranked_retrieval","provider_invocation","provider_usage","internal_trace")))
    def cleanup(self,state,manifest,request):
        if state is not None: state[1].close()
    def confirm(self,manifest,request,observation):
        self.gateway.confirm(manifest,request,observation)
