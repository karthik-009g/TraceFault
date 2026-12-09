"""Fail-closed telemetry allowlist. Never log rejected keys or values.

No arbitrary payload text, prompts, SQL, URLs, headers, identifiers, exception
messages or nested objects is emitted. Counts and fixed reasons describe gaps.
This is not a general PII detector for raw artifacts.
"""
from enum import StrEnum
from collections.abc import Mapping

class Stage(StrEnum):
    CASE="CASE"
    PREPARE="PREPARE"
    RETRIEVE="RETRIEVE"
    GENERATE="GENERATE"
    TOOL="TOOL"
    EXECUTE="EXECUTE"
    OBSERVE="OBSERVE"
    ORACLE="ORACLE"
    JUDGE="JUDGE"
    PERSIST="PERSIST"
    CLEANUP="CLEANUP"
    REPLAY="REPLAY"

class Gap(StrEnum):
    PAYLOAD_WITHHELD="PAYLOAD_WITHHELD"
    ATTRIBUTE_REDACTED="ATTRIBUTE_REDACTED"
    ATTRIBUTE_MISSING="ATTRIBUTE_MISSING"
    EVIDENCE_UNAVAILABLE="EVIDENCE_UNAVAILABLE"
    STAGE_FAILED="STAGE_FAILED"

ENUMS={
    "domain": frozenset(("SQL","RAG","AGENT","DATA_ML")),
    "mode": frozenset(("LIVE","FIXTURE","RECORDED_REPLAY","FAULT_INJECTED","COUNTERFACTUAL_REPLAY")),
    "outcome": frozenset(("COMPLETED","SUT_UNAVAILABLE","TIMEOUT","RATE_LIMITED","AUTH_FAILURE","SANDBOX_FAILURE","HARNESS_FAILURE","CANCELLED","SKIPPED","PASS","FAIL","INCONCLUSIVE","NOT_EVALUATED")),
}
NUMBERS={"http_status":(100,599),"retry_count":(0,1000),"input_tokens":(0,10**9),"output_tokens":(0,10**9),"row_count":(0,10**9),"retrieved_count":(0,10**9)}
BOOLEANS={"cache_hit","request_processed"}

def sanitize(attributes):
    if attributes is None: return {},()
    if not isinstance(attributes,Mapping): return {},(Gap.ATTRIBUTE_REDACTED,)
    # Bounded metadata; discard oversized maps instead of traversing raw payloads.
    if len(attributes)>64: return {},(Gap.ATTRIBUTE_REDACTED,)
    safe={}
    gaps=set()
    for key,value in attributes.items():
        if type(key) is not str:
            gaps.add(Gap.ATTRIBUTE_REDACTED)
        elif key in ENUMS and type(value) is str and value in ENUMS[key]:
            safe[key]=value
        elif key in NUMBERS and type(value) is int and NUMBERS[key][0]<=value<=NUMBERS[key][1]:
            safe[key]=value
        elif key in BOOLEANS and type(value) is bool:
            safe[key]=value
        elif key in ENUMS or key in NUMBERS or key in BOOLEANS:
            gaps.add(Gap.ATTRIBUTE_MISSING if value is None else Gap.ATTRIBUTE_REDACTED)
        else:
            gaps.add(Gap.ATTRIBUTE_REDACTED)
    return safe,tuple(sorted(gaps))
