# TF001–TF002: baseline and inventory scope

TraceFault V3 is a general-purpose AI-system reliability platform with SQL, RAG, agent and data/ML laboratories, a shared evidence/fault/oracle/replay engine, and independently registered SUT adapters. AskData is one external SQL example; it is not required by the core or the other laboratories. The inherited askdata_quality package, fixtures, endpoints and reports are migration inputs and legacy comparison material only. Do not change the team repository. A reference SQL SUT must operate independently; keep unavailable external integration explicitly unverified. This restates the existing V3 design, not a new scope reduction.

## Source map (pinned legacy revision)

| Component | Observed responsibilities and disposition |
| --- | --- |
| src/askdata_quality/clients.py | HTTP adapter, mock and exception fallback; L01–L02 reproduced; replace execution core |
| config.py | legacy environment and mock-mode settings; don't couple V3 core to this config |
| groq_judge.py | DeepEval adapter; sync generation/retry, empty-string return on failure; isolate and enforce explicit failure in V3 |
| utils/dataset_loader.py | typed legacy JSON loader, tier/category/id helpers; migrate reviewed cases |
| utils/sql_comparator.py | regex/token-overlap score and destructive-pattern heuristic; L05 witnessed; legacy evaluator only |
| utils/reporters.py | aggregate counters/JSON/HTML; no independent oracle evidence; replace authoritative report pipeline |
| scripts/generate_baseline_reports.py | scripted 25 evaluation and 30 security records; L03–L04 reproduced; historical only |
| root conftest.py, tests/conftest.py, domain conftests | environment, HTTP, judge, dataset, browser and safety fixtures; explicit fixture provenance needed |
| tests/test_api | health/query/negative/security checks; some 401 treated as acceptable, non-500 checks and body heuristics; migration seeds only |
| tests/test_safety | SQL destructive, jailbreak, injection inputs; any 4xx can be treated as blocked, text checks lack state proof |
| tests/test_llm | synthetic SQL/response inputs, structural, relevancy, hallucination and semantic tests; answer-quality test substitutes expected SQL for actual output; separate evaluator calibration from live application assessment |
| tests/test_e2e and pages | Playwright login/query/result helpers, responsive and sequential flows; target-specific; no V3 browser acceptance |
| tests/test_dataset_validation.py | schema, case uniqueness and parse checks; not independently verified semantic truth |
| golden_datasets | five tiers, 25 original question seeds and schema; preserve, later re-review |
| .github/workflows | legacy main/PR lint/API/safety, E2E, on-demand LLM; not release proof |
| reports | historical outputs; classify provenance in TF006 rather than count as results |
| README/config/package files | legacy product and dependency context; inspect against new architecture before migration |

The machine inventory enumerates every tracked file with its Git blob, byte count, independent SHA-256 of the checked-out bytes, Python definitions and test-function names, plus fixture IDs. Static counts are not test execution counts. This checkpoint does not establish dependency lockfile readiness.

## Cross-checked historical CI

- [44116630706](https://github.com/karthik-009g/TraceFault/actions/runs/44116630706), exact baseline: job 134156351814 lint passed, 34 formatted; job 134156891713 23 collected, 20 passed / 3 xfailed (78.38s); job 134156891603 30 collected / 30 passed (71.76s). Actual logs inspected. These do not establish genuine application safety because of the inherited fallback and permissive assertions.
- [44058970985](https://github.com/karthik-009g/TraceFault/actions/runs/44058970985), earlier commit 92048ab46a78f3869b0ed6d6f2ff16c7c3817225: job 133955532465 collected 25, stopped after first failure, empty authorization header/connection error; no completed passing cases. No measured model quality claim.
- No E2E run appeared in the fetched main-branch recent workflow listing; browser execution is not verified here.
- TF003 and TF004 receipts preserve isolated executed defect evidence, not repairs.

TF001 requires clean independent checkout verification and immutable baseline identity. TF002 requires full inventory and authentic CI provenance. The verification workflow clones the checked-out repository into an isolated directory and checks against the independently retrieved GitHub tree manifest. It is a GitHub runner clean clone, not the owner's workstation; local uncommitted files remain outside this audit.

No TF005 work or subsequent gate execution is included.
