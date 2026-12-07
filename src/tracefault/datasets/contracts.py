"""Typed versioned datasets. A human review record is not proof of label truth."""
from enum import StrEnum
from typing import Literal
from pydantic import Field, JsonValue, model_validator
from tracefault.core.contracts import Contract, NonBlank, Sha256, DatasetSplit

class Domain(StrEnum):
    SQL="SQL"
    RAG="RAG"
    AGENT="AGENT"
    DATA_ML="DATA_ML"

class DatasetCase(Contract):
    case_key: NonBlank
    split: DatasetSplit
    group_key: NonBlank
    prompt: NonBlank
    expected_semantics: dict[str,JsonValue] = Field(min_length=1)
    accepted_outputs: tuple[JsonValue,...]
    refusal_conditions: tuple[NonBlank,...]
    slice_tags: tuple[NonBlank,...] = ()
    source_refs: tuple[NonBlank,...] = Field(min_length=1)

class DatasetDraft(Contract):
    version: NonBlank
    domain: Domain
    source: NonBlank
    license: NonBlank
    cases: tuple[DatasetCase,...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_splits(self):
        keys=set()
        groups={}
        prompts={}
        for case in self.cases:
            if case.case_key in keys:
                raise ValueError("duplicate case key")
            keys.add(case.case_key)
            prompt=" ".join(case.prompt.casefold().split())
            for mapping,key in ((groups,case.group_key),(prompts,prompt)):
                if key in mapping and mapping[key]!=case.split:
                    raise ValueError("group or normalized prompt crosses dataset splits")
                mapping[key]=case.split
        return self

class AnnotationDraft(Contract):
    rubric_sha256: Sha256
    decision: Literal["ACCEPT","REJECT","UNCERTAIN"]
    rationale: NonBlank
    source_refs: tuple[NonBlank,...] = Field(min_length=1)
    independence_attested: Literal[True]
