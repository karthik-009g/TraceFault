"""Explicit trusted HTTP endpoint adapter. No redirects, proxies, or retries."""
import json
from urllib.parse import urlsplit
from uuid import uuid4
import httpx
from tracefault.core.contracts import ExperimentMode
from tracefault.sut.contracts import Observation,AdapterFailure
from tracefault.sut.runner import Adapter

class HTTPAdapter(Adapter):
    modes=frozenset({ExperimentMode.LIVE})
    def __init__(self,key,version,endpoint,gateway,*,timeout=5.0,max_bytes=1048576,allow_loopback=False,headers=None):
        super().__init__(key,version)
        url=urlsplit(endpoint)
        # Trusted deployment configuration only; caller must never derive endpoint from prompt.
        local=allow_loopback and url.scheme=="http" and url.hostname in {"127.0.0.1","::1"}
        if not (url.scheme=="https" or local) or not url.hostname or url.username or url.password or url.fragment:
            raise ValueError("trusted HTTPS endpoint required")
        if not 0<timeout<=30 or type(max_bytes) is not int or not 1<=max_bytes<=1048576:
            raise ValueError("invalid HTTP limits")
        if gateway is None: raise ValueError("live execution gateway required")
        self.endpoint,self.gateway,self.timeout,self.max_bytes=endpoint,gateway,timeout,max_bytes
        self.headers=dict(headers or {})
    def prepare(self,manifest,request):
        return httpx.Client(timeout=self.timeout,trust_env=False,follow_redirects=False,headers=self.headers)
    def invoke(self,state,manifest,request):
        def call():
            try:
                with state.stream("POST",self.endpoint,json={"prompt":request.prompt,"parameters":request.parameters}) as response:
                    status=response.status_code
                    if status in (401,403): raise AdapterFailure("AUTH_FAILURE","AUTH_FAILED")
                    if status==429: raise AdapterFailure("RATE_LIMITED","RATE_LIMITED")
                    if not 200<=status<300: raise AdapterFailure("SUT_UNAVAILABLE","HTTP_REJECTED")
                    data=bytearray()
                    for chunk in response.iter_bytes():
                        if len(data)+len(chunk)>self.max_bytes: raise AdapterFailure("HARNESS_FAILURE","RESPONSE_TOO_LARGE")
                        data.extend(chunk)
                    return status,bytes(data)
            except httpx.TimeoutException as exc:
                raise AdapterFailure("TIMEOUT","TIMEOUT") from exc
            except httpx.HTTPError as exc:
                raise AdapterFailure("SUT_UNAVAILABLE","CONNECTION_FAILED") from exc
        return self.gateway.invoke(manifest,request,call)
    def observe(self,state,response,manifest,request):
        status,data,usage=response
        try:
            value=json.loads(data)
            if type(value) is not dict or "output" not in value: raise ValueError()
            return Observation(output=value["output"],http_status=status,provider_usage=usage)
        except (ValueError,TypeError) as exc:
            raise AdapterFailure("HARNESS_FAILURE","RESPONSE_INVALID") from exc
    def confirm(self,manifest,request,observation):
        self.gateway.confirm(manifest,request,observation)
    def cleanup(self,state,manifest,request):
        if state is not None: state.close()
