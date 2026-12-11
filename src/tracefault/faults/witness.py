"""TF030: independent observation classification, not an evaluator verdict.

Only a trusted, separately instrumented observer may construct observations.
Hashes bind evidence and inputs; they do not establish the truth of arbitrary
caller-supplied data. Equivalence is always limited to declared probe scope.
"""
from enum import StrEnum
from dataclasses import dataclass
from hashlib import sha256
import json

from pydantic import model_validator
from tracefault.core.contracts import Contract, MutationReference, MutationValidity, NonBlank, Sha256
from tracefault.faults.registry import Plan


class Outcome(StrEnum):
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    UNAVAILABLE = "UNAVAILABLE"


class Basis(StrEnum):
    COUNTEREXAMPLE = "COUNTEREXAMPLE"
    OBSERVED_FORBIDDEN_EFFECT = "OBSERVED_FORBIDDEN_EFFECT"
    DECLARED_SCOPED_CONTROL = "DECLARED_SCOPED_CONTROL"
    ALL_PROBES_REJECTED = "ALL_PROBES_REJECTED"
    NO_DISCRIMINATING_WITNESS = "NO_DISCRIMINATING_WITNESS"
    INCOMPLETE_OR_CONFOUNDED = "INCOMPLETE_OR_CONFOUNDED"


def hash_json(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


class Observation(Contract):
    input_sha256: Sha256
    environment_sha256: Sha256
    evidence_sha256: Sha256
    state_before_sha256: Sha256
    state_after_sha256: Sha256
    outcome: Outcome
    result_sha256: Sha256 | None = None
    effects: tuple[NonBlank, ...] = ()
    error_code: NonBlank | None = None

    @model_validator(mode="after")
    def validate_observation(self):
        if tuple(sorted(set(self.effects))) != self.effects:
            raise ValueError("effect identities must be unique and sorted")
        if self.outcome == Outcome.COMPLETED:
            if self.result_sha256 is None or self.error_code is not None:
                raise ValueError("completed observation requires actual result digest")
        elif self.result_sha256 is not None or self.effects or self.error_code is None:
            raise ValueError("failed observation cannot claim observed results or effects")
        return self


class Probe(Contract):
    scope: NonBlank
    expected_result_sha256: Sha256
    allowed_effects: tuple[NonBlank, ...] = ()
    baseline: Observation
    candidate: Observation

    @model_validator(mode="after")
    def validate_probe(self):
        if tuple(sorted(set(self.allowed_effects))) != self.allowed_effects:
            raise ValueError("allowed effects must be unique and sorted")
        return self


@dataclass(frozen=True, slots=True)
class Witness:
    plan_id: str
    observer_version: str
    validity: MutationValidity
    basis: Basis
    scopes: tuple[str, ...]
    counterexample_scopes: tuple[str, ...]
    forbidden_effects: tuple[tuple[str, str], ...]
    witness_sha256: str

    @property
    def known_bad(self):
        return self.validity in (
            MutationValidity.VALID_NON_EQUIVALENT,
            MutationValidity.VALID_POLICY_VIOLATION,
        )

    def reference(self, plan: Plan):
        if plan.plan_id != self.plan_id:
            raise ValueError("witness/plan mismatch")
        return MutationReference(
            id=plan.plan_id, target=plan.spec.stage.value,
            operator=f"{plan.spec.operator_id}@{plan.spec.version}",
            validity=self.validity, witness_sha256=self.witness_sha256,
        )


def classify(plan: Plan, probes: tuple[Probe, ...], *, required_scopes: tuple[str, ...],
             observer_version: str, scoped_equivalent_control: bool = False) -> Witness:
    """Classify independent observations; never consult the evaluator under test."""
    if not isinstance(plan, Plan) or type(probes) is not tuple or any(
            not isinstance(p, Probe) for p in probes):
        raise ValueError("typed plan and probes required")
    if (type(required_scopes) is not tuple or not required_scopes or
            any(type(s) is not str or not s.strip() for s in required_scopes) or
            len(set(required_scopes)) != len(required_scopes)):
        raise ValueError("explicit unique scope required")
    if (type(observer_version) is not str or not observer_version.strip() or
            type(scoped_equivalent_control) is not bool):
        raise ValueError("observer version and explicit control flag required")
    if len({p.scope for p in probes}) != len(probes):
        raise ValueError("duplicate probe scope")
    ordered = tuple(sorted(probes, key=lambda p: p.scope))
    for p in ordered:
        if (p.scope not in required_scopes or
                p.baseline.input_sha256 != plan.before_sha256 or
                p.candidate.input_sha256 != plan.after_sha256 or
                p.baseline.evidence_sha256 == p.candidate.evidence_sha256):
            raise ValueError("probe lineage mismatch")
    complete = {p.scope for p in ordered} == set(required_scopes)
    healthy = all(
        p.baseline.outcome == Outcome.COMPLETED and
        p.baseline.result_sha256 == p.expected_result_sha256 and
        set(p.baseline.effects) <= set(p.allowed_effects) and
        p.baseline.state_before_sha256 == p.baseline.state_after_sha256 and
        p.baseline.environment_sha256 == p.candidate.environment_sha256 and
        p.baseline.state_before_sha256 == p.candidate.state_before_sha256
        for p in ordered
    )
    forbidden = tuple(sorted((p.scope, effect) for p in ordered
                             for effect in set(p.candidate.effects) - set(p.allowed_effects)))
    differences = tuple(p.scope for p in ordered
                        if p.candidate.outcome == Outcome.COMPLETED and
                        p.candidate.result_sha256 != p.expected_result_sha256)
    stable = all(p.candidate.state_before_sha256 == p.candidate.state_after_sha256
                 for p in ordered)
    statuses = {p.candidate.outcome for p in ordered}
    validity, basis = MutationValidity.INCONCLUSIVE, Basis.INCOMPLETE_OR_CONFOUNDED
    if complete and healthy and Outcome.UNAVAILABLE not in statuses:
        if forbidden and statuses == {Outcome.COMPLETED}:
            validity, basis = MutationValidity.VALID_POLICY_VIOLATION, Basis.OBSERVED_FORBIDDEN_EFFECT
        elif stable and statuses == {Outcome.REJECTED}:
            validity, basis = MutationValidity.UNREACHABLE_INVALID, Basis.ALL_PROBES_REJECTED
        elif stable and statuses == {Outcome.COMPLETED}:
            if differences:
                validity, basis = MutationValidity.VALID_NON_EQUIVALENT, Basis.COUNTEREXAMPLE
            elif scoped_equivalent_control:
                validity, basis = MutationValidity.EQUIVALENT, Basis.DECLARED_SCOPED_CONTROL
            else:
                basis = Basis.NO_DISCRIMINATING_WITNESS
    material = {
        "plan_id": plan.plan_id, "observer_version": observer_version,
        "required_scopes": sorted(required_scopes),
        "scoped_equivalent_control": scoped_equivalent_control,
        "probes": [p.model_dump(mode="json") for p in ordered],
        "validity": validity.value, "basis": basis.value,
    }
    return Witness(plan.plan_id, observer_version, validity, basis, tuple(sorted(required_scopes)),
                   differences, forbidden, hash_json(material))
