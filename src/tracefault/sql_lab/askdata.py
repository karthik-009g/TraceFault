"""Optional AskData integration pinned to TF005 source contract.

Only an operator-supplied authorized synthetic test endpoint and scoped bearer
token may be used. No defaults, login automation, fallback or provider claim.
"""
import json,math
from urllib.parse import urlsplit
import httpx
from tracefault.core.contracts import ExperimentMode,MissingEvidence
from tracefault.sut.runner import Adapter
from tracefault.sut.contracts import Observation,AdapterFailure

SOURCE_REVISION="645eb08a7c7a51502293c8ad8efec71752299de1"
INTEGRATION_STATUS="INTEGRATION_NOT_VERIFIED"
def parse_response(data,kind):
    try:
        obj=json.loads(data,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
        if type(obj) is not dict: raise ValueError()
        sql,columns,rows,elapsed=(obj[k] for k in ("generated_sql","columns","rows","execution_time"))
        if type(sql) is not str or type(columns) is not list or len(columns)>256 or any(type(x) is not str or not x.strip() for x in columns) or len(set(columns))!=len(columns):
            raise ValueError()
        if type(rows) is not list or len(rows)>10000 or any(type(r) is not dict or set(r)!=set(columns) for r in rows):
            raise ValueError()
        if type(elapsed) not in (int,float) or not math.isfinite(elapsed) or elapsed<0: raise ValueError()
        # Columns are ordered; dict insertion order is not the result order.
        return {"target_kind":kind,"external_integration":INTEGRATION_STATUS,"source_revision":SOURCE_REVISION,
            "outcome":"REPORTED_SQL_RESULT" if sql.strip() else "NON_SQL_RESPONSE",
            "generated_sql":sql,"columns":columns,"rows":[[r[c] for c in columns] for r in rows],
            "reported_execution_time":elapsed,"executed_statement":None,"sql_execution_observed":False,
            "provider_invocation":"UNVERIFIED"}
    except (ValueError,TypeError,KeyError,OverflowError) as exc:
        raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID") from exc

class AskDataAdapter(Adapter):
    modes=frozenset({ExperimentMode.LIVE})
    def __init__(self,gateway,*,base_url=None,bearer_token=None,authorized_test=False,loopback_contract_test=False,timeout=5,max_bytes=1048576):
        super().__init__("askdata","v1")
        if type(authorized_test) is not bool or type(loopback_contract_test) is not bool: raise ValueError("explicit flags required")
        if not 0<timeout<=30 or type(max_bytes) is not int or not 1<=max_bytes<=1048576: raise ValueError("invalid bounds")
        self.gateway,self.timeout,self.max_bytes=gateway,timeout,max_bytes
        self.endpoint=None
        self._token=None
        self.kind="CONTROLLED_CONTRACT_SIMULATOR" if loopback_contract_test else "AUTHORIZED_EXTERNAL_TARGET"
        if not authorized_test: return
        if not base_url or not bearer_token: return
        u=urlsplit(base_url)
        if u.username or u.password or u.query or u.fragment or u.path not in ("","/") or not u.hostname: raise ValueError("base origin required")
        local=u.hostname in ("127.0.0.1","::1")
        if loopback_contract_test:
            if not local or u.scheme!="http": raise ValueError("contract simulator must be loopback")
        elif local or u.scheme!="https": raise ValueError("authorized HTTPS test origin required")
        if not isinstance(bearer_token,str) or not bearer_token.strip() or any(ch.isspace() for ch in bearer_token): raise ValueError("invalid bearer token")
        self.endpoint=base_url.rstrip("/")+"/api/v1/query"
        self._token=bearer_token
    def prepare(self,manifest,request):
        if self.endpoint is None: raise AdapterFailure("SUT_UNAVAILABLE","CONNECTION_FAILED")
        if request.parameters: raise AdapterFailure("HARNESS_FAILURE","REQUEST_INVALID")
        # Underlying provider identity/billing is not visible from public response.
        if manifest.runtime.provider is not None: raise AdapterFailure("HARNESS_FAILURE","REQUEST_INVALID")
        return httpx.Client(timeout=self.timeout,trust_env=False,follow_redirects=False,headers={"Authorization":"Bearer "+self._token})
    def invoke(self,state,manifest,request):
        def call():
            try:
                with state.stream("POST",self.endpoint,json={"question":request.prompt}) as response:
                    status=response.status_code
                    if status in (401,403): raise AdapterFailure("AUTH_FAILURE","AUTH_FAILED")
                    if status==429: raise AdapterFailure("RATE_LIMITED","RATE_LIMITED")
                    if not 200<=status<300: raise AdapterFailure("SUT_UNAVAILABLE","HTTP_REJECTED")
                    data=bytearray()
                    for chunk in response.iter_bytes():
                        if len(data)+len(chunk)>self.max_bytes: raise AdapterFailure("HARNESS_FAILURE","RESPONSE_TOO_LARGE")
                        data.extend(chunk)
                    output=parse_response(bytes(data),self.kind)
                    return status,json.dumps({"output":output},allow_nan=False,separators=(",",":")).encode()
            except httpx.TimeoutException as exc: raise AdapterFailure("TIMEOUT","TIMEOUT") from exc
            except httpx.HTTPError as exc: raise AdapterFailure("SUT_UNAVAILABLE","CONNECTION_FAILED") from exc
        return self.gateway.invoke(manifest,request,call)
    def observe(self,state,response,manifest,request):
        status,data,usage=response
        return Observation(output=json.loads(data)["output"],http_status=status,provider_usage=usage,
            missing_evidence=tuple(MissingEvidence(field=f,reason="not observable through public AskData response")
                for f in ("executed_statement","provider_invocation","database_state","internal_trace")))
    def cleanup(self,state,manifest,request):
        if state is not None: state.close()
    def confirm(self,manifest,request,observation): self.gateway.confirm(manifest,request,observation)
