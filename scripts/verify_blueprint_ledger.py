"""Fail-closed ledger arithmetic and reviewed evidence validation.

This verifies integrity and declared acceptance contracts, not semantic truth
of arbitrary uploaded evidence. Only explicitly reviewed, pinned receipts count.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHA = re.compile(r"^[a-f0-9]{40}$")
DIGEST = re.compile(r"^(sha256:)?[a-f0-9]{64}$")
FROZEN_LEDGER_BLOB = "8b86d2bf967679db0bdd8afae381a1327416f51e"
FROZEN_LEDGER_VERSION = "TF-V3-LEDGER-1"
FROZEN_TOTAL_WEIGHT = 342


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.STDOUT)


def safe_file(root, path):
    f = (root / path).resolve()
    require(f.is_relative_to(root.resolve()) and f.is_file(), "missing/unsafe evidence path")
    return f


def blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def validate_ledger(ledger):
    tasks = ledger["tasks"]
    require(ledger["version"] == FROZEN_LEDGER_VERSION, "ledger version changed")
    ids = [f"TF{i:03d}" for i in range(1, 87)]
    require([t["id"] for t in tasks] == ids, "task IDs/order")
    require(all(type(t["weight"]) is int and 1 <= t["weight"] <= 5 for t in tasks), "invalid weight")
    require(all(t["criterion"].strip() for t in tasks), "missing criterion")
    require(sum(t["weight"] for t in tasks) == FROZEN_TOTAL_WEIGHT, "frozen denominator changed")
    require([g["id"] for g in ledger["gates"]] == [f"G{i}" for i in range(10)], "gate IDs")
    require([x for g in ledger["gates"] for x in g["task_ids"]] == ids, "gate membership")
    for g in ledger["gates"]:
        require(all(next(t for t in tasks if t["id"] == tid)["gate"] == g["id"] for tid in g["task_ids"]), "gate mismatch")
    for i, t in enumerate(tasks):
        require(t["depends_on"] == ([] if not i else [ids[i-1]]), "dependency mismatch")
    require(set(ledger["section_coverage"]) == {str(i) for i in range(21)}, "section coverage")
    for i, mapped in ledger["section_coverage"].items():
        require(mapped and mapped == [t["id"] for t in tasks if int(i) in t["blueprint_sections"]], "section mapping mismatch")
    ac = ledger["release_criteria"]
    require([r["id"] for r in ac] == [f"AC{i:02d}" for i in range(1,21)], "release checklist IDs")
    require(all(r["tasks"] and set(r["tasks"]) <= set(ids) and r["criterion"].strip() for r in ac), "release mapping")
    expected = {p+f"{i:02d}" for p,n in (("SQL",20),("RAG",15),("AG",18),("ML",15),("H",10)) for i in range(1,n+1)}
    families = ledger["fault_families"]
    require(len(families) == len(expected) and {f["id"] for f in families} == expected, "fault families")
    require(all(f["task"] in ids and len(f["required"]) == 4 for f in families), "fault obligations")
    return tasks


def check_g0(tid, receipt):
    v = receipt["verification"]
    conditions = {
        "TF001": lambda: v["clean_checkout_verified"] is True and v["git_fsck_exit_zero"] is True and v["tracked_files_verified"] == 54,
        "TF002": lambda: v["tracked_files_verified"] == 54 and v["python_files_parsed"] == 32 and v["legacy_case_count"] == 25 and v["workflow_count"] == 3 and receipt["historical_ci"]["llm"]["passed"] == 0,
        "TF003": lambda: v["tests_passed"] == 8 and v["tests_failed"] == 0 and v["source_blob_checks_passed"] is True,
        "TF004": lambda: v["tf004_methods"] == 5 and v["tests_passed"] == 13 and v["tests_failed"] == 0,
        "TF005": lambda: v["source_blobs_verified"] == 16 and v["static_contract_checks_passed"] == 17 and receipt["external_source"]["runtime_verified"] is False,
        "TF006": lambda: v["historical_reports_verified"] == 5 and v["classifications"] == {"LEGACY_SYNTHETIC":4,"LEGACY_RUNTIME_UNVERIFIED":1} and all(v[k] is True for k in ("original_content_preserved","generator_explicit_opt_in_verified","regenerated_json_html_labeled","overwrite_rejected")),
    }
    require(tid in conditions and conditions[tid](), "G0 observation mismatch: "+tid)


def verify_receipts(root, ledger, index):
    tasks = validate_ledger(ledger)
    locked_bytes = (root / "docs/TASK_LEDGER.json").read_bytes()
    require(blob(locked_bytes) == FROZEN_LEDGER_BLOB, "frozen ledger bytes changed")
    require(json.loads(locked_bytes) == ledger, "in-memory ledger differs from frozen file")
    by_id = {t["id"]:t for t in tasks}
    require(index["version"] == ledger["version"], "index version mismatch")
    verified = set()
    for entry in index["reviewed_receipts"]:
        require(entry["decision"] == "VERIFIED" and entry["review_basis"].strip(), "unreviewed receipt")
        path = safe_file(root, entry["path"])
        data = path.read_bytes()
        require(SHA.fullmatch(entry["blob"]) and blob(data) == entry["blob"], "receipt blob mismatch")
        r = json.loads(data)
        ids = r.get("checkpoints", [r.get("checkpoint")])
        require(ids == entry["tasks"] and ids and not verified.intersection(ids), "duplicate/mismatched receipt")
        require(set(ids) <= set(by_id), "unknown checkpoint")
        require(r["implementation_status"] == "IMPLEMENTED" and r["verification_status"] == "PASS", "receipt not passed")
        require(r["tested_sha"] == entry["sha"] and SHA.fullmatch(entry["sha"]), "tested revision mismatch")
        git(root, "merge-base", "--is-ancestor", entry["sha"], "HEAD")
        v = r["verification"]
        require(v["workflow_conclusion"] == "success" and v["command"].strip(), "failed execution")
        require(v["workflow_run_id"] == entry["run"] and v["job_id"] == entry["job"] and type(entry["run"]) is int and entry["run"] > 0 and type(entry["job"]) is int and entry["job"] > 0, "run identity")
        a = v["artifact"]
        require(type(a["id"]) is int and a["id"] > 0 and a["size_bytes"] > 0 and DIGEST.fullmatch(a["github_reported_zip_digest"]), "artifact identity/digest")
        require(isinstance(r["limitations"], list) and r["limitations"] and all(isinstance(x, str) and x.strip() for x in r["limitations"]), "missing limitations")
        if entry["format"] == "legacy_g0":
            for tid in ids:
                check_g0(tid, r)
        elif entry["format"] == "v1":
            require(len(ids) == 1 and r["ledger_version"] == ledger["version"], "receipt schema")
            t = by_id[ids[0]]
            require(r["criterion"] == t["criterion"] and v["exit_code"] == 0, "criterion/exit mismatch")
            require(v["mode"] in {"AUDIT","FIXTURE","LIVE","RECORDED_REPLAY","FAULT_INJECTED","COUNTERFACTUAL_REPLAY","HUMAN_REVIEW","INTEGRATION","MIXED"}, "unknown execution mode")
            require(t["evidence_scope"] not in {"LIVE","HUMAN_REVIEW"} or v["mode"] == t["evidence_scope"] or (v["mode"] == "MIXED" and t["evidence_scope"] in v.get("verified_modes",[])), "required evidence mode absent")
            require(bool(v["observations"]) and bool(v["evidence_files"]), "missing observations/files")
            for f in v["evidence_files"]:
                p = safe_file(root, f["path"])
                require(hashlib.sha256(p.read_bytes()).hexdigest() == f["sha256"], "evidence hash mismatch")
            if ids[0] == "TF007":
                require(v["ledger_self_tests_passed"] >= 10 and v["ledger_self_tests_failed"] == 0, "TF007 self-tests")
                require(v["ledger_blob"] == blob((root/"docs/TASK_LEDGER.json").read_bytes()), "ledger changed")
        else:
            raise ValueError("unknown receipt format")
        verified.update(ids)
    for tid in verified:
        require(set(by_id[tid]["depends_on"]) <= verified, "verified task has unverified dependency")
    return verified


def progress(ledger, verified):
    tasks = validate_ledger(ledger)
    total = sum(t["weight"] for t in tasks)
    done = sum(t["weight"] for t in tasks if t["id"] in verified)
    gates = [g["id"] for g in ledger["gates"] if set(g["task_ids"]) <= verified]
    # A mapped checklist item is only a candidate; independent release review is TF086.
    mapped = [r["id"] for r in ledger["release_criteria"] if set(r["tasks"]) <= verified]
    return {"ledger_version":ledger["version"],"verified_tasks":len(verified),"total_tasks":len(tasks),
            "verified_weight":done,"total_weight":total,"weighted_verification_percent":round(100*done/total,6),
            "unweighted_verification_percent":round(100*len(verified)/len(tasks),6),
            "accepted_gates":gates,"gate_count":len(gates),"total_gates":10,
            "release_criteria_task_coverage":mapped,"release_criteria_total":20,
            "deployment_ready":False if "TF086" not in verified else None,
            "verified_ids":sorted(verified)}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    ledger=read(ROOT/"docs/TASK_LEDGER.json")
    index=read(ROOT/"docs/receipts/INDEX.json")
    result=progress(ledger,verify_receipts(ROOT,ledger,index))
    print(json.dumps(result,sort_keys=True))
    if args.output:
        args.output.write_text(json.dumps(result,indent=2)+"\n")


if __name__ == "__main__":
    main()
