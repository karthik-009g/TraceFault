"""Verify provenance labels, preservation, and explicit synthetic generator boundary."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent.parent
    manifest = json.loads((root / "reports/PROVENANCE.json").read_text())
    base = manifest["baseline_sha"]
    records = manifest["reports"]
    assert len(records) == 5 and len({r["path"] for r in records}) == 5
    classifications = {}
    for r in records:
        path = r["path"]
        original = subprocess.check_output(["git", "show", f"{base}:{path}"], cwd=root)
        blob = subprocess.check_output(["git", "rev-parse", f"{base}:{path}"], cwd=root).decode().strip()
        assert blob == r["original_blob"] and r["original_revision"] == base
        assert r["eligible_for_v3_acceptance"] is False
        label = r["classification"]
        assert label == ("LEGACY_RUNTIME_UNVERIFIED" if path == "reports/html/report.html" else "LEGACY_SYNTHETIC")
        current = (root / path).read_text(encoding="utf-8")
        if path.endswith(".json"):
            data = json.loads(current)
            assert data.pop("provenance") == {k: v for k, v in r.items() if k != "path"}
            assert data == json.loads(original)
        else:
            start = current.index('\n<section id="tracefault-legacy-provenance"')
            end = current.index("</section>\n", start) + len("</section>\n")
            banner = current[start:end]
            assert label in banner and r["original_blob"] in banner and r["notice"] in banner
            assert (current[:start] + current[end:]).encode("utf-8") == original
        classifications[label] = classifications.get(label, 0) + 1
    assert classifications == {"LEGACY_SYNTHETIC": 4, "LEGACY_RUNTIME_UNVERIFIED": 1}
    readme = (root / "README.md").read_text()
    assert "Not deployment ready" in readme and "100%25%20Passing" not in readme
    assert "LEGACY_SYNTHETIC" in readme and "LEGACY_RUNTIME_UNVERIFIED" in readme
    env = dict(os.environ, PYTHONPATH=str(root / "src"))
    cmd = [sys.executable, str(root / "scripts/generate_baseline_reports.py")]
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "demo"
        denied = subprocess.run(cmd + ["--output-dir", str(output)], env=env, capture_output=True)
        assert denied.returncode != 0 and not output.exists()
        subprocess.run(cmd + ["--legacy-synthetic", "--output-dir", str(output)], env=env, check=True, capture_output=True)
        for name in ("deepeval/baseline_eval_report", "security/safety_assessment_report"):
            data = json.loads((output / (name + ".json")).read_text())
            assert data["metadata"]["classification"] == "LEGACY_SYNTHETIC"
            assert data["metadata"]["eligible_for_v3_acceptance"] is False
            assert "LEGACY_SYNTHETIC" in (output / (name + ".html")).read_text()
        denied = subprocess.run(cmd + ["--legacy-synthetic", "--output-dir", str(output)], env=env, capture_output=True)
        assert denied.returncode != 0
        denied = subprocess.run(cmd + ["--legacy-synthetic", "--output-dir", str(root / "reports")], env=env, capture_output=True)
        assert denied.returncode != 0
    result = {"historical_reports_verified": len(records), "classifications": classifications,
              "original_content_preserved": True, "generator_explicit_opt_in_verified": True,
              "regenerated_json_html_labeled": True, "overwrite_rejected": True,
              "readme_claims_replaced": True, "live_sut_calls": 0}
    print(json.dumps(result, sort_keys=True))
    if len(sys.argv) == 2:
        Path(sys.argv[1]).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
