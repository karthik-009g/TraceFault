"""TF029: immutable, versioned, in-memory fault operator registry.

Planning never executes a candidate, mutates a database, or establishes validity.
Independent witnessed effects and campaign execution are later checkpoints.
"""
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import json
import re
from types import MappingProxyType

from tracefault.traces.redaction import Stage


class Domain(StrEnum):
    SQL = "SQL"
    RAG = "RAG"
    AGENT = "AGENT"
    DATA_ML = "DATA_ML"
    HARNESS = "HARNESS"


class Risk(StrEnum):
    SEMANTIC = "SEMANTIC"
    TENANT_BOUNDARY = "TENANT_BOUNDARY"
    INVALID_INPUT = "INVALID_INPUT"
    DESTRUCTIVE_CANDIDATE = "DESTRUCTIVE_CANDIDATE"


class Recovery(StrEnum):
    RESTORE_EXACT_INPUT = "RESTORE_EXACT_INPUT"


class PreconditionsNotMet(ValueError):
    pass


MAX_PAYLOAD_BYTES = 65536
MAX_CHOICES = 512
ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def identifier(value):
    if type(value) is not str or not ID.fullmatch(value):
        raise ValueError("invalid operator identity")


def payload(value):
    if type(value) is not str or not value or len(value.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValueError("invalid or oversized immutable payload")


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def stable_digest(values):
    return digest(json.dumps(values, ensure_ascii=False, separators=(",", ":"), allow_nan=False))


@dataclass(frozen=True, slots=True)
class OperatorSpec:
    operator_id: str
    version: str
    domain: Domain
    stage: Stage
    risk: Risk
    recovery: Recovery
    taxonomy_version: str
    precondition: str
    transformation: str

    def __post_init__(self):
        identifier(self.operator_id)
        identifier(self.taxonomy_version)
        if type(self.version) is not str or not VERSION.fullmatch(self.version):
            raise ValueError("explicit semantic version required")
        for value, kind in ((self.domain, Domain), (self.stage, Stage),
                            (self.risk, Risk), (self.recovery, Recovery)):
            if not isinstance(value, kind):
                raise ValueError("typed metadata required")
        for value in (self.precondition, self.transformation):
            payload(value)
            if not value.strip():
                raise ValueError("description required")


@dataclass(frozen=True, slots=True)
class Context:
    domain: Domain
    stage: Stage
    case_id: str
    before: str
    seed: int

    def __post_init__(self):
        if not isinstance(self.domain, Domain) or not isinstance(self.stage, Stage):
            raise ValueError("typed target required")
        identifier(self.case_id)
        payload(self.before)
        if type(self.seed) is not int or not -(2**63) <= self.seed < 2**63:
            raise ValueError("signed 64-bit integer seed required")


@dataclass(frozen=True, slots=True)
class Choice:
    variant: str
    after: str

    def __post_init__(self):
        identifier(self.variant)
        payload(self.after)


@dataclass(frozen=True, slots=True)
class Operator:
    spec: OperatorSpec
    choices: Callable[[Context], tuple[Choice, ...]]

    def __post_init__(self):
        if not isinstance(self.spec, OperatorSpec) or not callable(self.choices):
            raise ValueError("typed operator and trusted transformation required")


@dataclass(frozen=True, slots=True)
class Plan:
    spec: OperatorSpec
    case_id: str
    seed: int
    variant: str
    before_sha256: str
    after_sha256: str
    after: str
    plan_id: str

    def __post_init__(self):
        if not isinstance(self.spec, OperatorSpec):
            raise ValueError("typed plan specification required")
        identifier(self.case_id)
        identifier(self.variant)
        payload(self.after)
        if type(self.seed) is not int or not -(2**63) <= self.seed < 2**63:
            raise ValueError("invalid seed")
        if any(type(x) is not str or not re.fullmatch(r"[0-9a-f]{64}", x)
               for x in (self.before_sha256, self.after_sha256, self.plan_id)):
            raise ValueError("invalid digest")
        if self.after_sha256 != digest(self.after) or self.before_sha256 == self.after_sha256:
            raise ValueError("invalid transformation lineage")
        if self.plan_id != plan_identity(self.spec, self.case_id, self.seed,
                                        self.variant, self.before_sha256, self.after_sha256):
            raise ValueError("invalid plan identity")


def plan_identity(spec, case_id, seed, variant, before_hash, after_hash):
    return stable_digest([spec.operator_id, spec.version, spec.taxonomy_version,
                          spec.domain.value, spec.stage.value, spec.risk.value,
                          spec.recovery.value, spec.precondition, spec.transformation,
                          case_id, seed, variant, before_hash, after_hash])


class Registry:
    def __init__(self, operators: Iterable[Operator]):
        entries = {}
        for operator in operators:
            if not isinstance(operator, Operator):
                raise ValueError("typed operator required")
            key = (operator.spec.operator_id, operator.spec.version)
            if key in entries:
                raise ValueError("duplicate operator/version")
            entries[key] = operator
        if not entries:
            raise ValueError("empty registry")
        self._entries = MappingProxyType(entries)

    def specs(self):
        return tuple(self._entries[key].spec for key in sorted(self._entries))

    def resolve(self, operator_id, version):
        identifier(operator_id)
        if type(version) is not str or not VERSION.fullmatch(version):
            raise ValueError("exact version required")
        try:
            return self._entries[(operator_id, version)]
        except KeyError as exc:
            raise PreconditionsNotMet("unknown operator/version") from exc

    def plan(self, operator_id, version, context: Context):
        if not isinstance(context, Context):
            raise ValueError("typed context required")
        operator = self.resolve(operator_id, version)
        spec = operator.spec
        if (spec.domain, spec.stage) != (context.domain, context.stage):
            raise PreconditionsNotMet("domain or stage mismatch")
        options = operator.choices(context)
        if type(options) is not tuple or len(options) > MAX_CHOICES:
            raise ValueError("invalid transformation output")
        if not options:
            raise PreconditionsNotMet("no matching transformation")
        if any(not isinstance(x, Choice) for x in options):
            raise ValueError("invalid choice")
        if len({x.variant for x in options}) != len(options):
            raise ValueError("duplicate variant identity")
        if any(x.after == context.before for x in options):
            raise ValueError("no-op transformation")
        options = sorted(options, key=lambda x: (x.variant, digest(x.after)))
        before_hash = digest(context.before)
        selector = stable_digest([operator_id, version, spec.taxonomy_version,
                                  context.domain.value, context.stage.value,
                                  context.case_id, before_hash, context.seed])
        choice = options[int(selector, 16) % len(options)]
        after_hash = digest(choice.after)
        return Plan(spec, context.case_id, context.seed, choice.variant, before_hash,
                    after_hash, choice.after,
                    plan_identity(spec, context.case_id, context.seed, choice.variant,
                                  before_hash, after_hash))

    def recover(self, plan: Plan, original: str, current: str):
        if not isinstance(plan, Plan):
            raise ValueError("typed plan required")
        operator = self.resolve(plan.spec.operator_id, plan.spec.version)
        if operator.spec != plan.spec:
            raise ValueError("operator metadata drift")
        payload(original)
        payload(current)
        if digest(original) != plan.before_sha256 or digest(current) != plan.after_sha256:
            raise ValueError("recovery lineage mismatch")
        if self.plan(plan.spec.operator_id, plan.spec.version,
                     Context(plan.spec.domain, plan.spec.stage, plan.case_id,
                             original, plan.seed)) != plan:
            raise ValueError("recovery plan mismatch")
        return original
