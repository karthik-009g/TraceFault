# TraceFault V3 — AI-system reliability engineering

**Status: development / G1 foundation. Not deployment ready.**

TraceFault is being redesigned into an application-independent platform for evaluation, tracing, controlled fault injection, evaluator adequacy, diagnosis, replay and release regression across SQL, RAG, agents and Data/ML systems. The original AskData-specific AI Quality Suite is a historical migration baseline, not the architecture of the new core.

## Evidence integrity

The previous repository's report generator emitted scripted values and compared expected SQL to itself. Its client could also silently synthesize successful responses after transport failures. These defects were reproduced in the pinned legacy audit; they are not yet repaired by a V3 implementation.

- [Legacy report provenance](reports/PROVENANCE.json): four scripted JSON/HTML reports are LEGACY_SYNTHETIC; the historical pytest HTML artifact is LEGACY_RUNTIME_UNVERIFIED. None qualifies for V3 acceptance.
- [Baseline audit](docs/audit/G0_BASELINE.md)
- [Optional external integration audit](docs/audit/TF005_EXTERNAL_INTEGRATION.md)
- [Original README and historical context](https://github.com/karthik-009g/TraceFault/blob/11ab67fefc43df537fd43de9f78e8fd97a5fed74/README.md) — historical claims, not verified V3 capabilities.

Original report bytes remain accessible at the pinned historical revision and are linked by blob identity in the provenance manifest. No claim of measured model quality, complete safety, production defects or deployment readiness is made from these historical files.

The new core package is independently installable and does not depend on AskData. PostgreSQL metadata persistence and its initial migration are implemented; local JWT authentication and scoped project/tenant RBAC are implemented. Durable execution workers and explicit fixture/replay/live adapter contracts are implemented; domain labs and full application orchestration remain pending. No V3 release until all original blueprint gates have verified receipts.

Dataset registry: sealed version and case records, canonical hashes, split checks, scoped reads and independent annotation provenance implemented at service level; see [TF011 design](docs/audit/TF011_DATASETS.md). Full UI and runtime integration remain pending.

## Synthetic local startup

Run `python scripts/bootstrap_env.py`, then `docker compose up --build -d --wait`. Check `docker compose exec api python -m tracefault.runtime doctor` and `docker compose exec api python -m tracefault.runtime status`. This is a foundation-only synthetic smoke run, not a production release. See [TF018 environment notes](docs/audit/TF018_ENVIRONMENT.md).
