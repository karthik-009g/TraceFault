"""Optional actual SDK integration for controlled TF033 advisory evidence.

No provider credentials, live claim or automatic fallback. This module is
separate from the locked runtime; optional libraries are imported only on use.
The trusted caller explicitly supplies the custom DeepEval model. The Groq
client is restricted to a caller-owned HTTP loopback endpoint.
"""
from hashlib import sha256
from importlib.metadata import version,PackageNotFoundError
from time import monotonic_ns
from urllib.parse import urlsplit
from tracefault.evaluators.baselines import Case,JudgeRecord,parse_json,_groq_score,_deepeval_score
from tracefault.evaluators.registry import BaselineFailureCode as Error

def _record(raw,backend,backend_version,model,rubric,status,response=None):
    return JudgeRecord(schema_version="tf-judge-record-v1",backend=backend,
        backend_version=backend_version,model=model,rubric_sha256=rubric,
        case_sha256=sha256(raw).hexdigest(),provenance="CONTROLLED_CONTRACT",
        status=status,response=response)

def _version(name):
    try:return version(name)
    except PackageNotFoundError:return "NOT_INSTALLED"

def groq_loopback(raw,*,base_url,model,rubric_sha256):
    case=Case.model_validate(parse_json(raw))
    u=urlsplit(base_url)
    if (u.scheme!="http" or u.hostname!="127.0.0.1" or not u.port or
        u.username or u.password or u.query or u.fragment or u.path not in ("","/")):
        raise ValueError("explicit IPv4 loopback origin required")
    v=_version("groq")
    if v=="NOT_INSTALLED":
        return _record(raw,"GROQ",v,model,rubric_sha256,Error.JUDGE_DEPENDENCY_MISSING.value)
    import groq,httpx
    try:
        with httpx.Client(trust_env=False,follow_redirects=False,timeout=3.0) as http:
            with groq.Groq(api_key="synthetic-local-no-provider",base_url=base_url,
                           http_client=http,max_retries=0,timeout=3.0) as client:
                reply=client.chat.completions.create(model=model,messages=[
                    {"role":"system","content":"Return a JSON object with one numeric score in [0,1]."},
                    {"role":"user","content":case.model_dump_json()}],temperature=0,
                    max_tokens=128)
                response=reply.model_dump(mode="json")
                _groq_score(response,model)
        return _record(raw,"GROQ",v,model,rubric_sha256,"COMPLETED",response)
    except groq.APITimeoutError:code=Error.JUDGE_TIMEOUT
    except groq.AuthenticationError:code=Error.JUDGE_AUTH_FAILURE
    except groq.RateLimitError:code=Error.JUDGE_RATE_LIMITED
    except groq.APIConnectionError:code=Error.JUDGE_UNAVAILABLE
    except groq.APIStatusError:code=Error.JUDGE_UNAVAILABLE
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):code=Error.JUDGE_RESPONSE_INVALID
    return _record(raw,"GROQ",v,model,rubric_sha256,code.value)

def deepeval_controlled(raw,*,custom_model,model,rubric_sha256,evaluation_steps):
    case=Case.model_validate(parse_json(raw))
    if type(evaluation_steps) is not tuple or not evaluation_steps or any(type(x) is not str or not x.strip() for x in evaluation_steps):
        raise ValueError("explicit frozen evaluation steps required")
    import json
    actual_rubric=sha256(json.dumps(evaluation_steps,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
    if actual_rubric!=rubric_sha256:raise ValueError("rubric drift")
    v=_version("deepeval")
    if v=="NOT_INSTALLED":
        return _record(raw,"DEEPEVAL",v,model,rubric_sha256,Error.JUDGE_DEPENDENCY_MISSING.value)
    from deepeval.metrics import GEval
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.test_case import LLMTestCase
    try:
        from deepeval.test_case import SingleTurnParams as Params
    except ImportError:
        from deepeval.test_case import LLMTestCaseParams as Params
    if not isinstance(custom_model,DeepEvalBaseLLM) or custom_model.get_model_name()!=model:
        raise ValueError("explicit named custom model required")
    try:
        metric=GEval(name="SQL Semantic Fidelity",evaluation_steps=list(evaluation_steps),
            evaluation_params=[Params.INPUT,Params.EXPECTED_OUTPUT,Params.ACTUAL_OUTPUT],
            model=custom_model,threshold=.75,async_mode=False)
        metric.measure(LLMTestCase(input=case.prompt,expected_output=case.expected,actual_output=case.actual))
        response={"metric":"SQL Semantic Fidelity","score":metric.score,"error":metric.error}
        _deepeval_score(response)
        return _record(raw,"DEEPEVAL",v,model,rubric_sha256,"COMPLETED",response)
    except TimeoutError:code=Error.JUDGE_TIMEOUT
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):code=Error.JUDGE_RESPONSE_INVALID
    except Exception:code=Error.JUDGE_UNAVAILABLE
    return _record(raw,"DEEPEVAL",v,model,rubric_sha256,code.value)
