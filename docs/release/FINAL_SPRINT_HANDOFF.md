# Final sprint handoff — frozen blueprint and local evidence

## Acceptance control

Do not alter docs/TASK_LEDGER.json, the reviewed receipt index rules, or the
sequential dependency chain to make progress appear larger. At the start of
this sprint 27 checkpoints/93 weighted points are accepted (27.19%). TF028 is
runtime-verified against seven reconstructed proof groups, not the unavailable
original section-4 wording. Explicit owner review is needed for that proposed
operational specification: docs/audit/TF028_PROOF_RECOVERY.md. TF029–032 have
runtime evidence but cannot be accepted before TF028. TF033 optional judge
runtime work is separate from genuine provider execution. TF034 independent
blind human calibration is an actual external requirement, not a coding task.

## Evidence map — exact revisions

| Claim | Tested revision | Run / artifact | Scope |
|---|---|---|---|
| 19 SQL integration records, two wrong HTTP 200 controls fail, unavailable invocation not evaluated | f45f2a78bac2ef25e67e26a0af576f4f61de805a | 48743173912 / 16500023526 | Controlled HTTP + real PostgreSQL; TF028 mapping provisional |
| 10 typed registry tests | 9db69816ba70f2f8581cf7cfcd4b2f60c31b712f | 48743885247 / 16500395937 | Actual local registry |
| Five validity categories, 13 pairs and 26 observations | 16e9fcd5ee2a672277d2d06a8d7876c5cbbce770 | 48754525346 / 16505520028 | Actual disposable PostgreSQL, replayed evidence |
| 42 evaluator and registry tests | e85a92d8e7cb2cae80e6c674f6e22663e2087c1b | 48755253401 / 16505218676 | Critical categorical vs uncertain advisory |
| Unified 367 valid faults, 130 controls | 0095057dec922e082af5b3124f7e51f641e385fc | 49240779240 / 16728947419 | Same revision synthetic four-domain campaign |
| Browser investigator, reviewed replay and blocked release export | 6ff421a97bc563bc41ed10167eff944dfce9d265 | 49235494001 / 16727555362 | Real Chromium and local backend, fixture profile only |
| Application defect baseline/mutant/restored exit 0/1/0; local clone and restart | 5d350cc6194e95a6bc9ab7a6c734410ff7052360 | 49240916531 / 16729053920 | Disposable local clone |
| Rescan after PyJWT upgrade | 5d350cc6194e95a6bc9ab7a6c734410ff7052360 | 49240916531 / 16728768236 | Three critical container findings remain |

For any run ID, use https://github.com/karthik-009g/TraceFault/actions/runs/<id>.
Artifacts have finite retention and must be preserved separately. A successful
scan is not security acceptance. See THREAT_MODEL.md and review documents.

## Four flagship examples and honest interview evidence (TF083/084 draft)

1. **SQL:** HTTP status is transport, not semantics. Show the inverted operator
   query that returns HTTP 200 but violates a frozen label on actual PostgreSQL.
   Explain bag/order semantics, independent expected result, restricted reader
   and before/after state. Reproduce via test_sql_adapters.py and
   test_sql_mutations.py in the G2 workflow.
2. **RAG:** a stale, apparently authoritative document is not applicable at the
   query date. Compare ranked evidence and citation validity, then explain
   the isolated applicability-first reranker. Run 49230626489: 400 paired
   outputs, Recall@1 3/120 to 120/120, zero new controlled regressions.
   Reproduce test_diagnosis_experiments.py; this is public synthetic data.
3. **Agent:** a success message cannot prove the correct state transition.
   Explain the trusted tool host, confirmation, before/after state, tenant
   boundaries and rollback. The unified agent campaign has 90 valid controlled
   faults and 30 controls; reproduce test_agent_mutations.py.
4. **ML:** higher recall can coincide with worse model behavior. Reproduce
   test_ml_lab.py and test_ml_mutations.py. The same 120 synthetic test rows
   yield ROC-AUC about .664 for the baseline and .336 for the planted
   polarity fault; accuracy .50 versus .30. Explain group/temporal isolation,
   train-only preprocessing, validation threshold and independent score witness.

Do not claim 100% real-world detection, production deployment, independent
human accuracy, or a live-provider benchmark. A defensible resume line:
"Implemented an evidence-linked reliability testbed across SQL, RAG, agents
and tabular ML; reproduced 367 independently witnessed controlled fault
instances and 130 controls at a single revision (run 49240779240)."
The author must personally understand and reproduce the result before using
that claim. Separate implementation assistance from independent ownership.

## 5-minute and 15-minute demonstrations

Five minutes: launch the local workbench, sign in, publish the synthetic
two-case dataset (expected labels 3 and 8), register experiment, submit,
refresh completed run, inspect one PASS and one FAIL, download an artifact
and explain its digest. State that this is a fixture demonstration, not
live SQL/RAG/agent/ML orchestration.

Fifteen minutes: add reviewer-approved fixture hypothesis, schedule the
candidate and negative control, show paired results FAIL/PASS/FAIL, verify
unaffected case and blocked release evidence. Then open the unified benchmark
artifact and walk through one raw record per domain; explain validity
exclusions, protected state and the unresolved acceptance blockers.

The default demo token may not grant every role. Use the disposable browser
test harness to exercise separate operator and reviewer accounts; do not
pretend a single operator is independent approval.

## Data and model cards

All reference data is synthetic; no claim of representative production
population or personal-data handling. SQL uses seeded shop snapshots; RAG
uses versioned policy documents; agent uses disposable synthetic tickets
and ACLs; ML has 720 observations across 60 account groups and three
chronological partitions (480/120/120). ML is a deterministic logistic
regression baseline, not a tuned production model. On the public held-out
partition it has modest discrimination; no test-set tuning or population
inference. Controlled fault counts are contract counterexamples, not
estimated rates of natural failure. Human judge calibration and genuinely
independent held-out sets are not yet available.

## Independent developer exercise (TF085, not completed)

Without AI assistance, reproduce the local stack and a failed fixture
case. Explain every request, SQL row, lease, trace, evidence hash and
assessment transition. Implement a nontrivial fix to a new defect chosen
by another reviewer, add a regression and demonstrate failed-before/
passed-after logs. Record your own commands, explanation and reviewer
feedback. This file is an exercise specification, not evidence it was done.

## Release decision

BLOCKED. Original proof/taxonomy approvals, independent human/hidden
evidence, genuine provider calls, all H01–10/EXP01–08 requirements, residual
security findings, full retention/PII controls, authorized staging,
independent owner exercise and final approval remain open. Never merge to
main, tag or publicly deploy from this handoff.

## Final-sprint acceptance candidates

TF028–033 exact runtime receipt candidates are preserved under docs/receipt_candidates/. Run `python scripts/verify_candidate_receipts.py` for a hypothetical integrity dry-run. It does not update the official index. The six candidates represent 23 weighted points; if the owner explicitly approves the reconstructed TF028 proof mapping and the receipts are reviewed/indexed, the contiguous chain can reach TF033 (116/342, 33.918129%). TF034 independently human-labeled blind calibration remains the next external blocker. Actual optional DeepEval/Groq integration evidence: run 49553104836 / artifact 16883824562, controlled model/loopback only; real provider calls remain TF077.

## Owner approval and acceptance update

The owner approved the seven reconstructed TF028 groups, without claiming historical equivalence. See docs/audit/TF028_OWNER_APPROVAL.json. TF028–033 indexed after runtime and dry-run review. Expected official ledger 116/342, 33 checkpoints; verify via scripts/verify_blueprint_ledger.py. TF034 actual independent human calibration remains the next sequential dependency.
