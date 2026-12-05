# G0 baseline audit — TraceFault V3

Status: PARTIAL / static remote-source audit only. No G0 acceptance or implementation credit is claimed.
Baseline: `11ab67fefc43df537fd43de9f78e8fd97a5fed74` (tree `66c5f346d8a342f88581d02cee0ae1713c9e53fe`).
Source inspected through GitHub; the local working tree, clean clone, and AskData runtime were not inspected in this checkpoint.

## Scope

Retain repository history and original datasets. V3 introduces a new `src/tracefault/` core; the existing `src/askdata_quality/` package is a legacy baseline, not independent ground truth. Do not rewrite history, access production data, or modify AskData without authorization.

## Static findings (pinned baseline)

| ID | Evidence | Observation | Required reproduction |
| --- | --- | --- | --- |
| L01 | [clients.py lines 46–62](https://github.com/karthik-009g/TraceFault/blob/11ab67fefc43df537fd43de9f78e8fd97a5fed74/src/askdata_quality/clients.py#L46-L62) | health_check returns synthetic HTTP 200 on exceptions even when mock_mode=False | Inject transport failure and demonstrate false healthy result |
| L02 | [clients.py lines 64–120](https://github.com/karthik-009g/TraceFault/blob/11ab67fefc43df537fd43de9f78e8fd97a5fed74/src/askdata_quality/clients.py#L64-L120) | submit_query replaces 408/504 and connection/timeout exceptions with synthetic responses; raw query and page methods also fall back | Controlled unavailable, timeout, and HTTP-error cases; distinguish explicitly requested fixture mode |
| L03 | [report generator](https://github.com/karthik-009g/TraceFault/blob/11ab67fefc43df537fd43de9f78e8fd97a5fed74/scripts/generate_baseline_reports.py#L34-L58) | Fixed per-tier metrics, expected SQL compared with itself, status passed and duration 450 ms; no observed SUT response in loop | Generate into temporary directory; verify predetermined pass/metric inputs and lack of runtime evidence |
| L04 | [report generator security section](https://github.com/karthik-009g/TraceFault/blob/11ab67fefc43df537fd43de9f78e8fd97a5fed74/scripts/generate_baseline_reports.py#L71-L112) | Thirty predetermined passed security records with 65 ms duration; no target execution | Generate isolated report and verify provenance, not application security |
| L05 | [SQL comparator](https://github.com/karthik-009g/TraceFault/blob/11ab67fefc43df537fd43de9f78e8fd97a5fed74/src/askdata_quality/utils/sql_comparator.py) | Regex clause extraction, word-token overlap, threshold 0.85; inequality polarity may be ignored by word-token overlap | Compare greater-than versus less-than predicates; independently witness distinct row results on synthetic boundary data |

These are static observations and proposed reproduction procedures, not fresh executed test results.

## Inventory

- Existing package: clients, config, Groq judge, dataset loader, SQL comparator and reporters.
- Five v1 golden dataset files and JSON schema.
- API, safety, LLM, dataset validation and browser tests.
- Three workflows: ci, e2e and llm-eval (on-demand).
- Generated HTML/JSON reports remain historical; require explicit LEGACY_SYNTHETIC classification where derived from scripted values.
- No published V3 core, domain labs, worker, database migration, deployment stack, independent oracle engine, or release ledger at baseline.

## Historical CI evidence

Prior CI run [44116630706](https://github.com/karthik-009g/TraceFault/actions/runs/44116630706) passed on baseline. API job reported 20 passed and 3 xfailed; safety job reported 30 passed. Permissive transport behavior prevents interpreting these counts as independent live safety proof. Prior LLM run [44058970985](https://github.com/karthik-009g/TraceFault/actions/runs/44058970985) failed on the first of 25 collected cases with an empty Bearer header; this is not a measured model-quality result.

## Outstanding G0 acceptance

- Verify a clean local clone, environment and working-tree state (TF001).
- Complete exhaustive source/test/fixture inventory and authentic CI evidence map (TF002).
- Execute reproducible legacy defect probes and preserve actual outputs (TF003–TF004).
- Inspect authorized AskData API integration and permitted instrumentation (TF005).
- Relabel/archive scripted reports without erasing historical files (TF006).
- Freeze original V3 requirement mappings, dependencies, measurable gates, and receipt validator (TF007).

No new runtime verification, benchmark results, live provider calls or deployment was performed. No gate is accepted by publishing this audit.
