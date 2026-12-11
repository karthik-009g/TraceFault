"""Replay a completed campaign's classification from recorded evidence, not the SUT.

The expected SHA-256 must come from trusted, independently retained metadata.
This verifies internal evidence lineage, not the truth of the observer or the
historical registry's transformation code. Only complete campaigns are accepted.
Export is deliberately opt-in and restricted to synthetic fixtures by callers.
"""
from dataclasses import asdict
import json
from hashlib import sha256

from tracefault.faults.campaign import Item, Manifest, Policy, Record, Report, item_seed, manifest_identity
from tracefault.faults.registry import Domain, Stage, Risk, Recovery, OperatorSpec, Plan, digest
from tracefault.faults.witness import Probe, classify

SCHEMA = "tf-campaign-replay-v1"
MAX_BYTES = 16 * 1024 * 1024


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def capture(manifest, prepared, report, probes_by_plan):
    """No database calls; record the complete manifest, plans and typed probes."""
    return canonical({
        "schema": SCHEMA, "manifest": asdict(manifest),
        "plans": [asdict(plan) for _, plan in prepared],
        "probes": {key: [p.model_dump(mode="json") for p in probes]
                   for key, probes in probes_by_plan.items()},
        "report": asdict(report),
    })


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _manifest(raw):
    policy = raw["policy"]
    policy = Policy(**(policy | {"domains": tuple(Domain(v) for v in policy["domains"]),
                                "risks": tuple(Risk(v) for v in policy["risks"])}))
    items = tuple(Item(**(i | {"domain": Domain(i["domain"]), "stage": Stage(i["stage"]),
                               "scopes": tuple(i["scopes"])})) for i in raw["items"])
    return Manifest(**(raw | {"policy": policy, "items": items}))


def _plan(raw):
    s = raw["spec"]
    spec = OperatorSpec(**(s | {"domain": Domain(s["domain"]), "stage": Stage(s["stage"]),
                                "risk": Risk(s["risk"]), "recovery": Recovery(s["recovery"])}))
    return Plan(**(raw | {"spec": spec}))


def replay(data: bytes, *, expected_sha256: str):
    if type(data) is not bytes or not 0 < len(data) <= MAX_BYTES:
        raise ValueError("invalid evidence size")
    if sha256(data).hexdigest() != expected_sha256:
        raise ValueError("external evidence digest mismatch")
    try:
        obj = json.loads(data, object_pairs_hook=_unique_object)
        if set(obj) != {"schema", "manifest", "plans", "probes", "report"} or obj["schema"] != SCHEMA:
            raise ValueError("invalid replay schema")
        if obj["report"]["status"] != "COMPLETED":
            raise ValueError("incomplete campaign cannot be accepted by complete replay")
        manifest = _manifest(obj["manifest"])
        items = sorted(manifest.items, key=lambda x: (x.domain.value, x.stage.value,
                       x.operator_id, x.operator_version, x.case_id))
        plans = tuple(_plan(p) for p in obj["plans"])
        if len(plans) != len(items) or len({p.plan_id for p in plans}) != len(plans):
            raise ValueError("plan count or identity mismatch")
        if set(obj["probes"]) != {p.plan_id for p in plans}:
            raise ValueError("missing or unexpected probe groups")
        records = []
        attempts = 0
        for item, plan in zip(items, plans, strict=True):
            spec = plan.spec
            if ((spec.operator_id, spec.version, spec.domain, spec.stage, plan.case_id,
                 plan.seed, plan.before_sha256) !=
                (item.operator_id, item.operator_version, item.domain, item.stage, item.case_id,
                 item_seed(manifest, item), digest(item.before)) or
                    spec.domain not in manifest.policy.domains or spec.risk not in manifest.policy.risks):
                raise ValueError("plan/manifest or policy mismatch")
            probes = tuple(Probe.model_validate(p) for p in obj["probes"][plan.plan_id])
            if len(probes) != len(item.scopes) or {p.scope for p in probes} != set(item.scopes):
                raise ValueError("incomplete or duplicate probes")
            attempts += len(probes)
            witness = classify(plan, probes, required_scopes=item.scopes,
                               observer_version=manifest.observer_version,
                               scoped_equivalent_control=item.scoped_equivalent_control)
            records.append(Record(plan.plan_id, spec.operator_id, spec.version, plan.case_id,
                                  plan.variant, plan.before_sha256, plan.after_sha256, witness, None))
        if attempts > manifest.policy.max_probes:
            raise ValueError("probe budget exceeded")
        result = Report(manifest_identity(manifest, tuple(zip(items, plans, strict=True))),
                        "COMPLETED", tuple(records), len(plans), attempts)
        if canonical(asdict(result)) != canonical(obj["report"]):
            raise ValueError("replayed report differs from recorded report")
        return result
    except (KeyError, TypeError, AttributeError, OverflowError, UnicodeError) as exc:
        raise ValueError("invalid replay evidence") from exc
