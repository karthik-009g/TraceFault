"""TF035: evidence-bound, instance-level adequacy, not a release verdict."""
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
import json
import re


class Truth(StrEnum):
    BAD = "BAD"
    HEALTHY = "HEALTHY"
    INVALID = "INVALID"
    INCONCLUSIVE = "INCONCLUSIVE"
    SUPPLEMENTAL = "SUPPLEMENTAL"


class Decision(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    NOT_EVALUATED = "NOT_EVALUATED"
    INCONCLUSIVE = "INCONCLUSIVE"


def check_hash(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("exact evidence digest required")


def nonblank(value):
    if type(value) is not str or not value.strip() or len(value) > 256:
        raise ValueError("bounded identifier required")


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class Label:
    unit_id: str
    cluster_id: str
    stratum: str
    truth: Truth
    evidence_sha256: str

    def __post_init__(self):
        for value in (self.unit_id, self.cluster_id, self.stratum):
            nonblank(value)
        if not isinstance(self.truth, Truth):
            raise ValueError("typed independent truth required")
        check_hash(self.evidence_sha256)


@dataclass(frozen=True, slots=True)
class Prediction:
    unit_id: str
    decision: Decision
    evidence_sha256: str

    def __post_init__(self):
        nonblank(self.unit_id)
        if not isinstance(self.decision, Decision):
            raise ValueError("typed evaluator decision required")
        check_hash(self.evidence_sha256)


@dataclass(frozen=True, slots=True)
class Evaluator:
    evaluator_id: str
    version_sha256: str
    predictions: tuple[Prediction, ...]

    def __post_init__(self):
        nonblank(self.evaluator_id)
        check_hash(self.version_sha256)
        if type(self.predictions) is not tuple or any(not isinstance(p, Prediction) for p in self.predictions):
            raise ValueError("typed immutable predictions required")
        if len({p.unit_id for p in self.predictions}) != len(self.predictions):
            raise ValueError("duplicate evaluator unit")


def index(labels, evaluator):
    if type(labels) is not tuple or not labels or any(not isinstance(x, Label) for x in labels):
        raise ValueError("nonempty typed label set required")
    if len(labels) > 10000 or len({x.unit_id for x in labels}) != len(labels):
        raise ValueError("oversized or duplicate label set")
    if not isinstance(evaluator, Evaluator):
        raise ValueError("versioned evaluator required")
    strata = {}
    for x in labels:
        if strata.setdefault(x.cluster_id, x.stratum) != x.stratum:
            raise ValueError("dependence cluster crosses strata")
    predictions = {p.unit_id: p for p in evaluator.predictions}
    if set(predictions) - {x.unit_id for x in labels}:
        raise ValueError("prediction without independent label")
    return predictions


def ratio(a, b):
    return a / b if b else None


def summarize(labels, evaluator):
    predictions = index(labels, evaluator)
    raw = Counter({x: 0 for x in ("TP", "FP", "FN", "TN")})
    excluded = Counter({x.value: 0 for x in (Truth.INVALID, Truth.INCONCLUSIVE, Truth.SUPPLEMENTAL)})
    unassessed = Counter({x: 0 for x in ("MISSING", "ERROR", "NOT_EVALUATED", "INCONCLUSIVE")})
    eligible_by_truth = Counter({Truth.BAD.value: 0, Truth.HEALTHY.value: 0})
    missed_by_truth = Counter({Truth.BAD.value: 0, Truth.HEALTHY.value: 0})
    excluded_decisions = Counter()
    for label in labels:
        p = predictions.get(label.unit_id)
        if label.truth not in (Truth.BAD, Truth.HEALTHY):
            excluded[label.truth.value] += 1
            excluded_decisions[p.decision.value if p else "MISSING"] += 1
            continue
        eligible_by_truth[label.truth.value] += 1
        if p is None or p.decision not in (Decision.PASS, Decision.FAIL):
            unassessed[p.decision.value if p else "MISSING"] += 1
            missed_by_truth[label.truth.value] += 1
            continue
        raw[("TP" if p.decision == Decision.FAIL else "FN") if label.truth == Truth.BAD
            else ("FP" if p.decision == Decision.FAIL else "TN")] += 1
    tp, fp, fn, tn = (raw[k] for k in ("TP", "FP", "FN", "TN"))
    assessed = sum(raw.values())
    eligible = sum(eligible_by_truth.values())
    return {
        "evaluator_id": evaluator.evaluator_id, "version_sha256": evaluator.version_sha256,
        "total_units": len(labels), "eligible": eligible, "assessed": assessed,
        "confusion": dict(raw), "excluded": dict(excluded),
        "excluded_decisions": dict(sorted(excluded_decisions.items())),
        "eligible_unassessed": dict(unassessed), "eligible_by_truth": dict(eligible_by_truth),
        "unassessed_by_truth": dict(missed_by_truth),
        "recall": ratio(tp, tp + fn), "specificity": ratio(tn, tn + fp),
        "false_pass_rate": ratio(fn, tp + fn), "false_reject_rate": ratio(fp, tn + fp),
        "accuracy": ratio(tp + tn, assessed), "coverage": ratio(assessed, eligible),
        "known_bad_detection_lower_bound": ratio(tp, eligible_by_truth["BAD"]),
        "healthy_acceptance_lower_bound": ratio(tn, eligible_by_truth["HEALTHY"]),
        "denominator_basis": "unique independently labeled instances; rates conditional on assessed eligible units",
        "release_eligible": False,
    }
