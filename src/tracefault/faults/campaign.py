"""TF031: deterministic bounded campaign orchestration with explicit observer trust.

No network or database calls are made here. The trusted observer owns actual
per-operation timeouts and sandbox enforcement. The elapsed budget is checked
between calls and after return, not represented as a hard interrupt.
"""
from dataclasses import dataclass
from time import monotonic_ns

from tracefault.faults.registry import Context, Domain, Risk, Registry, Stage, identifier, stable_digest
from tracefault.faults.witness import Probe, Witness, classify, hash_json


@dataclass(frozen=True, slots=True)
class Policy:
    policy_id: str
    version: str
    domains: tuple[Domain, ...]
    risks: tuple[Risk, ...]
    max_plans: int
    max_probes: int
    max_elapsed_ms: int

    def __post_init__(self):
        identifier(self.policy_id)
        identifier(self.version)
        for values, kind in ((self.domains, Domain), (self.risks, Risk)):
            if (type(values) is not tuple or not values or any(not isinstance(x, kind) for x in values)
                    or len(set(values)) != len(values)):
                raise ValueError("explicit typed policy scope required")
        for value, maximum in ((self.max_plans, 1000), (self.max_probes, 10000),
                               (self.max_elapsed_ms, 600000)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("invalid campaign budget")


@dataclass(frozen=True, slots=True)
class Item:
    operator_id: str
    operator_version: str
    domain: Domain
    stage: Stage
    case_id: str
    before: str
    scopes: tuple[str, ...]
    scoped_equivalent_control: bool = False

    def __post_init__(self):
        identifier(self.operator_id)
        identifier(self.operator_version)
        Context(self.domain, self.stage, self.case_id, self.before, 0)
        if (type(self.scopes) is not tuple or not self.scopes or
                any(type(s) is not str or not s.strip() for s in self.scopes) or
                len(set(self.scopes)) != len(self.scopes) or
                type(self.scoped_equivalent_control) is not bool):
            raise ValueError("explicit unique probe scope and control flag required")


@dataclass(frozen=True, slots=True)
class Manifest:
    campaign_id: str
    seed: int
    observer_version: str
    policy: Policy
    items: tuple[Item, ...]

    def __post_init__(self):
        identifier(self.campaign_id)
        identifier(self.observer_version)
        if type(self.seed) is not int or not -(2**63) <= self.seed < 2**63:
            raise ValueError("signed 64-bit campaign seed required")
        if (not isinstance(self.policy, Policy) or type(self.items) is not tuple or
                not self.items or any(not isinstance(x, Item) for x in self.items)):
            raise ValueError("typed nonempty manifest required")
        keys = [(x.operator_id, x.operator_version, x.domain, x.stage, x.case_id) for x in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate campaign item")
        if len(self.items) > self.policy.max_plans or sum(len(x.scopes) for x in self.items) > self.policy.max_probes:
            raise ValueError("campaign exceeds declared budget")


@dataclass(frozen=True, slots=True)
class Record:
    plan_id: str
    operator_id: str
    operator_version: str
    case_id: str
    variant: str
    before_sha256: str
    after_sha256: str
    witness: Witness | None
    error: str | None


@dataclass(frozen=True, slots=True)
class Report:
    manifest_sha256: str
    status: str
    records: tuple[Record, ...]
    planned: int
    probes_attempted: int

    @property
    def known_bad(self):
        return sum(r.witness is not None and r.witness.known_bad for r in self.records)


def item_seed(manifest, item):
    seed = int(stable_digest([manifest.seed, item.operator_id, item.operator_version,
                             item.domain.value, item.stage.value, item.case_id])[:16], 16)
    return seed - 2**64 if seed >= 2**63 else seed


def prepare(registry: Registry, manifest: Manifest):
    if not isinstance(registry, Registry) or not isinstance(manifest, Manifest):
        raise ValueError("typed campaign inputs required")
    planned = []
    for item in sorted(manifest.items, key=lambda x: (x.domain.value, x.stage.value,
                       x.operator_id, x.operator_version, x.case_id)):
        # Check policy before calling any transformation.
        spec = registry.resolve(item.operator_id, item.operator_version).spec
        if spec.domain not in manifest.policy.domains or spec.risk not in manifest.policy.risks:
            raise ValueError("campaign policy denied operator")
        seed = item_seed(manifest, item)
        plan = registry.plan(item.operator_id, item.operator_version,
                             Context(item.domain, item.stage, item.case_id, item.before, seed))
        planned.append((item, plan))
    keys = {(p.spec.domain, p.spec.stage, p.spec.operator_id, p.spec.version,
             p.case_id, p.after_sha256) for _, p in planned}
    if len(keys) != len(planned):
        raise ValueError("duplicate mutation identity")
    return manifest_identity(manifest, planned), tuple(planned)


def manifest_identity(manifest, planned):
    policy = manifest.policy
    return hash_json({
        "campaign_id": manifest.campaign_id, "seed": manifest.seed,
        "observer_version": manifest.observer_version,
        "policy": {"id": policy.policy_id, "version": policy.version,
                   "domains": sorted(x.value for x in policy.domains),
                   "risks": sorted(x.value for x in policy.risks),
                   "max_plans": policy.max_plans, "max_probes": policy.max_probes,
                   "max_elapsed_ms": policy.max_elapsed_ms},
        "plans": [[p.plan_id, sorted(i.scopes), i.scoped_equivalent_control] for i, p in planned],
    })


def execute_campaign(registry: Registry, manifest: Manifest, observe, *, cancelled=lambda: False):
    """Observe each declared probe once, without retry or evaluator feedback."""
    if not callable(observe) or not callable(cancelled):
        raise ValueError("trusted observer and cancellation callback required")
    identity, planned = prepare(registry, manifest)
    started = monotonic_ns()
    records = []
    attempts = 0
    stopped = None
    def expired():
        return monotonic_ns() - started >= manifest.policy.max_elapsed_ms * 1_000_000
    for item, plan in planned:
        probes = []
        error = None
        witness = None
        for scope in sorted(item.scopes):
            if cancelled():
                stopped = error = "CANCELLED"
                break
            if expired() or attempts >= manifest.policy.max_probes:
                stopped = error = "BUDGET_EXHAUSTED"
                break
            attempts += 1
            try:
                probe = observe(item, plan, scope)
                if not isinstance(probe, Probe) or probe.scope != scope:
                    raise ValueError("unexpected probe")
                probes.append(probe)
            except Exception:
                error = "OBSERVATION_FAILED"
                break
            if expired():
                stopped = error = "BUDGET_EXHAUSTED"
                break
            if cancelled():
                stopped = error = "CANCELLED"
                break
        if error is None:
            try:
                witness = classify(plan, tuple(probes), required_scopes=item.scopes,
                                   observer_version=manifest.observer_version,
                                   scoped_equivalent_control=item.scoped_equivalent_control)
            except ValueError:
                error = "WITNESS_REJECTED"
        records.append(Record(plan.plan_id, plan.spec.operator_id, plan.spec.version,
                              plan.case_id, plan.variant, plan.before_sha256, plan.after_sha256,
                              witness, error))
        if stopped:
            break
    status = stopped or ("INCOMPLETE" if any(r.error for r in records) else "COMPLETED")
    return Report(identity, status, tuple(records), len(planned), attempts)
