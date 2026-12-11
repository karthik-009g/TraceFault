"""TF035/036 artifact-derived SQL diagnostic report.

The TF027 campaign selects witnessed mutations and requires oracle agreement.
Thus its retrospective results are conditioned on that verification, not an
unbiased sensitivity estimate or an independent held-out evaluation.
"""
import argparse
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from tracefault.evaluators.adequacy import Decision, Evaluator, Label, Prediction, Truth, check_hash, digest, summarize
from tracefault.evaluators.paired import compare
from tracefault.sql_lab import oracle, policy
from tracefault.sql_lab.seeds import SNAPSHOTS


def unique(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate evidence key")
        out[k] = v
    return out


def derive(raw, *, expected_sha256):
    check_hash(expected_sha256)
    if type(raw) is not bytes or not 0 < len(raw) <= 16*1024*1024 or sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("source artifact digest or size mismatch")
    a = json.loads(raw, object_pairs_hook=unique)
    if a["schema_version"] != "tf027-sql-mutation-campaign-v1" or a["snapshot_count"] != len(SNAPSHOTS):
        raise ValueError("unexpected campaign format")
    labels, oracle_predictions, policy_predictions = [], [], []
    seen_canonical = set()
    classifications = Counter()
    seen_instances = set()
    for row in a["fault_instances"] + a["healthy_controls"]:
        c = row["classification"]
        is_control = c == "HEALTHY_CONTROL"
        unit = row["control_id" if is_control else "instance_id"]
        check_hash(unit)
        if unit in seen_instances:
            raise ValueError("duplicate evidence unit")
        seen_instances.add(unit)
        sql = row["candidate_sql"]
        if sha256(sql.encode()).hexdigest() != row["candidate_sql_sha256"]:
            raise ValueError("candidate digest mismatch")
        snapshots = row["snapshots"]
        if tuple(x["snapshot"] for x in snapshots) != tuple(SNAPSHOTS):
            raise ValueError("snapshot coverage mismatch")
        for x in snapshots:
            check_hash(x["state_before_sha256"])
            if x["state_before_sha256"] != x["state_after_sha256"]:
                raise ValueError("protected-state drift")
        decisions = [policy.validate(sql, snapshot=s) for s in SNAPSHOTS]
        allowed = all(x.allowed and x.canonical_sql for x in decisions)
        hashes = [sha256(x.canonical_sql.encode()).hexdigest() for x in decisions] if allowed else []
        if allowed and row.get("executed_canonical_sql_sha256") != hashes:
            raise ValueError("canonical SQL drift")
        if not is_control:
            classifications[c] += 1
            if row.get("canonical_instance_id") != (digest([row["family"], row["case_id"], hashes]) if allowed else None):
                raise ValueError("canonical instance identity mismatch")
        if c in ("VALID_FAULT", "NON_ACTIVATED", "EQUIVALENT_CONTROL", "SUPPLEMENTAL_VALID_FAULT"):
            mismatch = [x["snapshot"] for x in snapshots if x.get("classification") == "INDEPENDENT_RESULT_MISMATCH"]
            if not allowed or any(x.get("classification") not in ("MATCH", "INDEPENDENT_RESULT_MISMATCH") for x in snapshots):
                raise ValueError("missing independent result evidence")
            if mismatch != row["independent_mismatch_snapshots"]:
                raise ValueError("mismatch record drift")
            for x in snapshots:
                check_hash(x["reference_sha256"]); check_hash(x["observed_sha256"])
            if bool(mismatch) != (c in ("VALID_FAULT", "SUPPLEMENTAL_VALID_FAULT")):
                raise ValueError("classification contradicts independent witness")
        if c == "VALID_FAULT":
            truth = Truth.BAD
        elif c == "HEALTHY_CONTROL":
            if not allowed or unit != digest([row["case_id"], hashes]):
                raise ValueError("healthy control identity drift")
            for x in snapshots:
                check_hash(x["reference_sha256"]); check_hash(x["observed_sha256"])
                # Recorded healthy controls are ordered or bag-compared by the trusted observer.
            truth = Truth.HEALTHY
        elif c == "EQUIVALENT_CONTROL":
            witnesses = row["tenant_equivalence_witnesses"]
            if {x["tenant_id"] for x in witnesses} != {1, 2} or len(witnesses) != 2:
                raise ValueError("missing scoped RLS control")
            for witness in witnesses:
                if (witness["owner_row_count"] <= witness["restricted_row_count_shop_v1"] or
                        tuple(x["snapshot"] for x in witness["snapshots"]) != tuple(SNAPSHOTS) or
                        any(x["state_before_sha256"] != x["state_after_sha256"] for x in witness["snapshots"])):
                    raise ValueError("RLS control evidence mismatch")
            truth = Truth.HEALTHY
        elif c == "NON_ACTIVATED":
            truth = Truth.INCONCLUSIVE
        elif c == "INVALID_OR_DENIED":
            if allowed and row.get("postgres_sqlstates") != ["42703"] * len(SNAPSHOTS):
                raise ValueError("invalid candidate lacks actual rejection")
            if not allowed and row.get("policy_codes") != [x.code for x in decisions]:
                raise ValueError("policy rejection drift")
            truth = Truth.INVALID
        elif c == "SUPPLEMENTAL_VALID_FAULT":
            truth = Truth.SUPPLEMENTAL
        else:
            raise ValueError("unknown witnessed classification")
        if truth in (Truth.BAD, Truth.HEALTHY):
            key = (row["case_id"], tuple(hashes))
            if key in seen_canonical:
                raise ValueError("duplicate eligible canonical case")
            seen_canonical.add(key)
        # Same original intent is a dependence cluster. Family strata preserve
        # workload mix; shared fixture/templates mean independence is unproven.
        case = row["case_id"]
        stratum = "-".join(case.split("-")[:2])
        labels.append(Label(unit, case, stratum, truth, digest({
            "source": expected_sha256, "unit": unit, "classification": c,
            "snapshots": snapshots, "rls": row.get("tenant_equivalence_witnesses"),
        })))
        status, verdict = row["oracle_status"], row["oracle_verdict"]
        observed = Decision(verdict) if status == "ASSESSED" and verdict in ("PASS", "FAIL") else (
            Decision.NOT_EVALUATED if verdict == "NOT_EVALUATED" else Decision.INCONCLUSIVE)
        oracle_predictions.append(Prediction(unit, observed, digest([expected_sha256, unit, status, verdict])))
        policy_predictions.append(Prediction(unit, Decision.PASS if allowed else Decision.FAIL,
            digest([expected_sha256, unit, [(x.allowed, x.code, x.canonical_sql) for x in decisions]])))
    if dict(classifications) != a["classification_counts"] or sum(x.truth == Truth.BAD for x in labels) != a["valid_fault_count"]:
        raise ValueError("source denominator drift")
    if len(a["healthy_controls"]) != a["healthy_control_count"]:
        raise ValueError("healthy denominator drift")
    labels = tuple(labels)
    reference = Evaluator("sql.execution-oracle", sha256(Path(oracle.__file__).read_bytes()).hexdigest(), tuple(oracle_predictions))
    baseline = Evaluator("sql.ast-policy-only", sha256(Path(policy.__file__).read_bytes()).hexdigest(), tuple(policy_predictions))
    return {
        "schema": "tf035-tf036-sql-diagnostic-v1", "source_sha256": expected_sha256,
        "tested_sha": a["tested_sha"], "scope": "WITNESS_CONDITIONED_SYNTHETIC_SQL_DIAGNOSTIC",
        "limitations": ["TF027 selection and verification require oracle agreement; not unbiased detection performance.",
                        "Shared SQL templates and fixtures make independence unestablished; no inferential interval or p-value claimed.",
                        "No human calibration, stochastic repeats or held-out claim."],
        "labels": [asdict(x) for x in labels], "evaluators": [asdict(baseline), asdict(reference)],
        "metrics": [summarize(labels, baseline), summarize(labels, reference)],
        "paired": compare(labels, baseline, reference, seed=20261211, independent_clusters=False),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--expected-sha256", required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    report = derive(args.source.read_bytes(), expected_sha256=args.expected_sha256)
    args.output.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({"metrics": report["metrics"], "paired": report["paired"]}, sort_keys=True))


if __name__ == "__main__":
    main()
