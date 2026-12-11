# TF028 — provisional recovered integration proof specification

The frozen ledger requires seven section-4 proof cases, real PostgreSQL, wrong HTTP200 fails, unavailable live error and exact evidence. The original V3 section-4 case wording was not recovered. These seven operational proof groups are a proposed reconstruction, not a claim of historical equivalence. The ledger, acceptance denominator and dependencies are unchanged. Acceptance is blocked pending provenance/owner review of the reconstruction and actual verified evidence.

| Proof | Independent witness |
|---|---|
| P01 | Healthy and result-equivalent SQL through controlled HTTP; actual three-snapshot execution matches frozen labels. |
| P02 | HTTP 200 does not establish correctness: wrong generated SQL with apparently correct rows fails; correct SQL with wrong reported rows also fails. |
| P03 | Strict/inclusive numeric boundary and omitted temporal bound produce observable result mismatches. |
| P04 | Distinct aggregation versus duplicate count, preserving bag semantics. |
| P05 | NULL aggregate semantics and ordered result mismatch. |
| P06 | Both-tenant RLS controls, policy-denied destructive SQL, independent restricted-role write denial and unchanged protected state. |
| P07 | Actual loopback connection refusal under LIVE execution yields SUT_UNAVAILABLE, no observation, no oracle call, no PASS. |

Existing reference adapter, durable HTTP observation receipt, independent SQL oracle and execution integrity contracts are reused. The HTTP server is a controlled contract simulator, not AskData or live provider inference; PostgreSQL execution is real. Reported HTTP rows are compared against the frozen shop_v1 intent label and actual reference output separately from generated SQL semantics across three snapshots. This is a benchmark harness, not a production external response grading contract. A benchmark record is not a release approval. Raw evidence is exported by CI; independent review remains required.

Historical grounding: the recovered reference and frozen ledger establish the seven-group requirement; the earlier 03_ACCEPTANCE_AND_FAULTS catalogue establishes boundary, RLS, count/NULL, integrity and denied-write examples. Exact original mapping is not verified.
