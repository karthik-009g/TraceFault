# TraceFault V3 — AI-system reliability engineering

**Development candidate, locally reproducible. Not deployment ready; public release BLOCKED.**
The frozen ledger currently accepts 33/86 checkpoints (116/342 weighted points).
See [status](docs/STATUS.md) and [release handoff](docs/release/FINAL_SPRINT_HANDOFF.md).
Local runtime verification is broader than formal blueprint acceptance.

TraceFault separates SUT execution, independent behavioral oracles, evaluator
adequacy and controlled fault diagnosis. It contains four disposable synthetic
reference labs (SQL, RAG, agents and Data/ML), a durable PostgreSQL/Redis control
plane, a Next.js workbench and evidence-linked counterfactual replay.

## Run locally

Prerequisites: Docker with Compose, Python 3.11, Node 22 and npm.
Use a clean checkout of the engineering branch, not a production environment.

    cd workbench
    npm install --package-lock-only --ignore-scripts --no-audit --no-fund
    npm ci --ignore-scripts --no-audit --no-fund
    npm run typecheck
    npm run build
    cd ..
    python scripts/bootstrap_env.py
    docker compose -f compose.yaml -f compose.workbench.yaml up --build -d --wait
    docker compose exec api python -m tracefault.runtime doctor
    docker compose exec api python -m tracefault.runtime demo-token

Open the configured loopback URL (default http://127.0.0.1:8000/workbench/).
Paste the short-lived demo token. The workbench only dispatches a bounded
two-case synthetic fixture profile; the four reference labs run separately.
The API is bound to localhost; PostgreSQL, Redis and worker remain on the
internal bridge. Do not expose this configuration publicly.

Reproduction drill (Linux, Docker and Node/Python prerequisites; uses disposable
clone and Compose volumes): bash scripts/release_clean_clone.sh /tmp/tf-reproduction

## Architecture and scope

- Core contracts, scoped JWT/RBAC, sealed datasets, fenced worker leases,
  durable case records, traces, content-addressed artifacts.
- SQL: disposable PostgreSQL, restricted readers, RLS, independent semantic
  comparisons over three snapshots, witnessed mutation campaign.
- RAG: versioned synthetic corpus, reference retrieval/generation, citation and
  freshness checks, controlled mutation and candidate reranking.
- Agent: disposable PostgreSQL tools, server-authorized effects, state/trajectory
  oracle, confirmation and idempotency controls.
- Data/ML: synthetic temporal/account-group isolation, train-only preprocessing,
  logistic regression, validation threshold, metrics and perturbations.
- Diagnosis: frozen stage artifacts, controlled substitutions, paired regression;
  workbench reviewer-authorized fixture replays with release permanently blocked
  for the local profile.

## Verified evidence and limitations

[Unified benchmark run](https://github.com/karthik-009g/TraceFault/actions/runs/49240779240):
367 valid witnessed controlled faults and 130 healthy/equivalent controls,
same revision. Not natural model accuracy or an independently hidden benchmark.
68 domain family IDs have observed cases; original H01–10 and EXP01–08 remain
unverified. [Clean-clone/security run](https://github.com/karthik-009g/TraceFault/actions/runs/49240916531):
local reproduction and actual false-green defect/revert passed; remaining
vulnerability findings block release. [Threat model](docs/release/THREAT_MODEL.md).

No production deployment, provider billing/variance, independent human labels,
complete PII/retention enforcement or release approval is established.
The historical AskData-specific comparator and reports are retained as legacy
evidence only, never as V3 ground truth. Four scripted reports are
`LEGACY_SYNTHETIC`; the historical pytest HTML is `LEGACY_RUNTIME_UNVERIFIED`. See [legacy provenance](reports/PROVENANCE.json)
and [baseline audit](docs/audit/G0_BASELINE.md).
