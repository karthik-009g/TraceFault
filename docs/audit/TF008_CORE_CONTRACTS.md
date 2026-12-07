# TF008 — Core contract design

First-party distribution `tracefault` installs a wheel containing only `src/tracefault`. Legacy source remains in repository for the pinned G0 baseline, with legacy dependencies optional; the core imports none of those packages. Exact Pydantic version is initially pinned, with full dependency/environment lock and Compose work still TF018.

The contracts implement V3 sections 1.1, 1.3, 1.4: explicit execution/assessment statuses, mode and purpose, evidence grades, strict typed run manifest and per-case records, separate SQL generation/execution, source lineage, state digests, evaluator/version references and provider usage without guessing cost. Hashes identify evidence but are not proof of actual observations. Contract-level validation rejects inconsistent records; adapters, persisted state, true provider instrumentation and independent oracles are not implemented by this checkpoint. Auth context is an asserted input until TF010/TF017 actually establish identity.

No external provider or SUT is invoked by these tests. Test data is synthetic; LIVE labels in unit objects exercise schema invariants and are not actual live observations. No deployment or G1 gate acceptance. Run the package-only tests through the clean-wheel workflow, independent of AskData or historical pytest fixtures.
