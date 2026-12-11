"""TF036: matched decisions, stratified cluster bootstrap, guarded exact McNemar.

Descriptive effect on jointly assessed units; inference does not generalize
beyond the declared independent cluster assumption. No stochastic-repeat claim.
"""
from collections import defaultdict
from math import comb
from random import Random

from tracefault.evaluators.adequacy import Decision, Truth, index


def _correct(label, decision):
    return int((label.truth == Truth.BAD and decision == Decision.FAIL) or
               (label.truth == Truth.HEALTHY and decision == Decision.PASS))


def _quantile(values, q):
    pos = (len(values) - 1) * q
    i = int(pos)
    return values[i] + (values[min(i + 1, len(values) - 1)] - values[i]) * (pos - i)


def compare(labels, baseline, candidate, *, seed, resamples=2000, independent_clusters=False):
    if (type(seed) is not int or not -(2**63) <= seed < 2**63 or
            type(resamples) is not int or not 200 <= resamples <= 10000 or
            type(independent_clusters) is not bool):
        raise ValueError("explicit bounded statistical configuration required")
    a, b = index(labels, baseline), index(labels, candidate)
    if (baseline.evaluator_id, baseline.version_sha256) == (candidate.evaluator_id, candidate.version_sha256):
        raise ValueError("distinct evaluator identities required")
    clusters = defaultdict(lambda: [0, 0])
    strata = defaultdict(set)
    cells = {"both_correct": 0, "baseline_only": 0, "candidate_only": 0, "both_wrong": 0}
    eligible = jointly = left_only = right_only = neither = 0
    eligible_clusters = defaultdict(int)
    for label in sorted(labels, key=lambda x: x.unit_id):
        if label.truth not in (Truth.BAD, Truth.HEALTHY):
            continue
        eligible += 1
        eligible_clusters[label.cluster_id] += 1
        x, y = a.get(label.unit_id), b.get(label.unit_id)
        xa = x is not None and x.decision in (Decision.PASS, Decision.FAIL)
        ya = y is not None and y.decision in (Decision.PASS, Decision.FAIL)
        if not (xa and ya):
            left_only += int(xa)
            right_only += int(ya)
            neither += int(not xa and not ya)
            continue
        jointly += 1
        u, v = _correct(label, x.decision), _correct(label, y.decision)
        cells[("both_correct" if v else "baseline_only") if u else
              ("candidate_only" if v else "both_wrong")] += 1
        clusters[label.cluster_id][0] += v-u
        clusters[label.cluster_id][1] += 1
        strata[label.stratum].add(label.cluster_id)
    effect = (cells["candidate_only"] - cells["baseline_only"]) / jointly if jointly else None
    ci = None
    if not independent_clusters:
        bootstrap_status = "INDEPENDENCE_NOT_ESTABLISHED"
    elif jointly != eligible or not jointly:
        bootstrap_status = "INCOMPLETE_PAIRS"
    elif any(len(group) < 2 for group in strata.values()):
        bootstrap_status = "INSUFFICIENT_CLUSTERS_PER_STRATUM"
    elif len(clusters) * resamples > 5_000_000:
        bootstrap_status = "RESAMPLING_BUDGET_EXCEEDED"
    else:
        rng = Random(seed)
        groups = [sorted(strata[k]) for k in sorted(strata)]
        sampled = []
        for _ in range(resamples):
            d = n = 0
            for group in groups:
                for _ in group:
                    delta, count = clusters[rng.choice(group)]
                    d += delta
                    n += count
            sampled.append(d / n)
        sampled.sort()
        ci = [_quantile(sampled, .025), _quantile(sampled, .975)]
        bootstrap_status = "CONDITIONAL_ON_DECLARED_INDEPENDENT_CLUSTERS"
    p = None
    if not independent_clusters:
        mcnemar_status = "INDEPENDENCE_NOT_ESTABLISHED"
    elif not jointly or jointly != eligible:
        mcnemar_status = "INCOMPLETE_PAIRS"
    elif any(n != 1 for n in eligible_clusters.values()):
        mcnemar_status = "WITHIN_CLUSTER_DEPENDENCE"
    else:
        m, n = cells["baseline_only"], cells["candidate_only"]
        total = m+n
        p = min(1.0, 2 * sum(comb(total, k) for k in range(min(m, n)+1)) / 2**total) if total else 1.0
        mcnemar_status = "EXACT_CONDITIONAL_ON_DECLARED_INDEPENDENCE"
    return {
        "baseline": [baseline.evaluator_id, baseline.version_sha256],
        "candidate": [candidate.evaluator_id, candidate.version_sha256],
        "eligible": eligible, "jointly_assessed": jointly, "baseline_only_assessed": left_only,
        "candidate_only_assessed": right_only, "neither_assessed": neither,
        "paired_correctness": cells, "accuracy_difference": effect,
        "clusters": len(clusters), "strata": {s: len(g) for s, g in sorted(strata.items())},
        "bootstrap": {"method": "stratified whole-cluster percentile", "seed": seed,
                      "resamples": resamples, "confidence_level": .95,
                      "status": bootstrap_status, "interval": ci},
        "mcnemar": {"status": mcnemar_status, "exact_two_sided_p": p},
        "stochastic_uncertainty": "NOT_ESTIMATED_NO_REPEAT_RUNS",
        "release_eligible": False,
    }
