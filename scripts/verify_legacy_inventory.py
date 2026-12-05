"""Verify a fresh baseline checkout against the independently fetched GitHub tree."""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root, manifest_path, output):
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    commit = git(root, "rev-parse", "HEAD").decode().strip()
    tree = git(root, "rev-parse", "HEAD^{tree}").decode().strip()
    assert commit == manifest["baseline_sha"], "Baseline commit differs"
    assert tree == manifest["baseline_tree_sha"], "Baseline tree differs"
    assert not git(root, "status", "--porcelain", "--untracked-files=all").strip()
    assert not git(root, "fsck", "--full").strip()  # no unexpected object output
    entries = {}
    for record in git(root, "ls-tree", "-r", "-z", "HEAD").split(b"\0"):
        if not record:
            continue
        metadata, path = record.decode().split("\t", 1)
        mode, kind, oid = metadata.split()
        assert kind == "blob"
        entries[path] = (mode, oid)
    expected = {r["path"]: (r["mode"], r["sha"]) for r in manifest["files"]}
    assert len(expected) == manifest["file_count"]
    assert entries == expected, "Tracked baseline inventory mismatch"
    inventory = []
    ids = []
    tier_counts = {}
    for item in manifest["files"]:
        path = item["path"]
        f = root / path
        assert f.is_file() and not f.is_symlink(), path
        assert f.stat().st_size == item["size"], path
        assert git(root, "hash-object", "--no-filters", path).decode().strip() == item["sha"], path
        row = dict(item, sha256=sha256(f))
        if path.endswith(".py"):
            syntax = ast.parse(f.read_text(encoding="utf-8"), filename=path)
            defs = [n for n in ast.walk(syntax) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
            row["definitions"] = [{"name": n.name, "line": n.lineno, "kind": type(n).__name__} for n in defs]
            row["test_functions"] = [n.name for n in defs if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")]
        if path.startswith("golden_datasets/v1/") and path.endswith(".json"):
            cases = json.loads(f.read_text(encoding="utf-8"))["cases"]
            row["case_ids"] = [c["id"] for c in cases]
            ids.extend(row["case_ids"])
            tier_counts[path] = len(cases)
        inventory.append(row)
    assert len(ids) == 25 and len(ids) == len(set(ids))
    assert len(tier_counts) == 5
    workflows = [p for p in entries if p.startswith(".github/workflows/")]
    assert len(workflows) == 3
    assert not git(root, "status", "--porcelain", "--untracked-files=all").strip()
    result = {
        "baseline_commit": commit, "baseline_tree": tree,
        "clean_checkout_verified": True, "git_fsck_exit_zero": True,
        "files_verified": len(inventory),
        "python_files_parsed": sum("definitions" in r for r in inventory),
        "static_test_functions": sum(len(r.get("test_functions", [])) for r in inventory),
        "workflow_count": len(workflows), "dataset_tier_counts": tier_counts,
        "unique_legacy_case_ids": len(ids), "files": inventory,
        "limitations": "Static definitions are not collected or executed test counts; no target or model invocation.",
    }
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "files"}, sort_keys=True))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: verify_legacy_inventory.py BASELINE_DIR MANIFEST OUTPUT")
    verify(*(Path(a).resolve() for a in sys.argv[1:]))
