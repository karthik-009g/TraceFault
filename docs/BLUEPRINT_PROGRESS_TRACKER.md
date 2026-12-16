# TraceFault V3 — frozen blueprint progress tracker

Evidence snapshot: dec8ce47ced5d48db231e27f464c75c10758aab8, branch `engineering/tracefault-v3`. Frozen ledger blob `8b86d2bf967679db0bdd8afae381a1327416f51e`. This is a derived review tracker, not a replacement ledger or release approval.

## Official acceptance

- 116/342 weighted points = **33.92%**; 33/86 tasks = 38.37%.
- G0–G2 accepted; TF034 is the first open dependency.
- 45 further checkpoints have scoped runtime evidence; this is evidence coverage, NOT additional accepted credit or a claim that their full criteria pass.
- 2 documentation drafts; 5 external/staging checkpoints pending; 1 final release blocked.
- Official verifier in [G4 run](https://github.com/karthik-009g/TraceFault/actions/runs/49576463468) and [G5 run](https://github.com/karthik-009g/TraceFault/actions/runs/49576463626) confirms unchanged acceptance. Latest [G6 metrics and official verifier](https://github.com/karthik-009g/TraceFault/actions/runs/49619434320) confirms 116/342. Latest [G7 replay and official verifier](https://github.com/karthik-009g/TraceFault/actions/runs/49738013813) confirms unchanged acceptance. Latest [G5 contract run](https://github.com/karthik-009g/TraceFault/actions/runs/49582013697) independently confirms the same ledger totals. Latest [G5 safety run](https://github.com/karthik-009g/TraceFault/actions/runs/49594510799) also confirms 116/342. Latest [G6 reproduction run](https://github.com/karthik-009g/TraceFault/actions/runs/49612614940) confirms unchanged acceptance.

## Gate breakdown

| Gate | Blueprint tasks | Accepted | Accepted weight | Scoped runtime evidence (not accepted) | Other open |
|---|---:|---:|---:|---:|---:|
| G0 Audit | 7 | 7 | 8/8 | 0 | 0 |
| G1 Foundation | 12 | 12 | 51/51 | 0 | 0 |
| G2 SQL Lab | 9 | 9 | 38/38 | 0 | 0 |
| G3 Fault engine | 9 | 5 | 19/37 | 4 | 0 |
| G4 RAG Lab | 7 | 0 | 0/30 | 7 | 0 |
| G5 Agent Lab | 7 | 0 | 0/32 | 6 | 1 |
| G6 Data/ML Lab | 6 | 0 | 0/25 | 6 | 0 |
| G7 Diagnosis | 7 | 0 | 0/31 | 7 | 0 |
| G8 Workbench | 10 | 0 | 0/42 | 10 | 0 |
| G9 Release | 12 | 0 | 0/48 | 5 | 7 |

## Checkpoint-by-checkpoint verification

ACCEPTED = indexed receipt; SCOPED_RUNTIME_EVIDENCE = relevant passing local runtime evidence, possibly only partial criterion; DOCS_DRAFT = documentation present without acceptance; EXTERNAL_OR_STAGING_PENDING = missing actual external/owner/staging evidence; RELEASE_BLOCKED = final decision unavailable. Every nonaccepted task remains dependency-blocked by TF034 or later criteria. Run links refer to specific historical tested revisions, not a claim that every historical test was rerun at the tracker commit.

### G0 — Audit

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF001 Repository baseline | Clean pinned clone, tree and file identity; git fsck succeeds. | 1 | ACCEPTED | [Run 47560844164](https://github.com/karthik-009g/TraceFault/actions/runs/47560844164) · [receipt](receipts/TF001-TF002/legacy-baseline-inventory.json) | Accepted under frozen ledger; see receipt limitations. |
| TF002 Source inventory | Every baseline file inventoried; historical CI logs and limitations mapped. | 1 | ACCEPTED | [Run 47560844164](https://github.com/karthik-009g/TraceFault/actions/runs/47560844164) · [receipt](receipts/TF001-TF002/legacy-baseline-inventory.json) | Accepted under frozen ledger; see receipt limitations. |
| TF003 Transport defect reproduction | Pinned baseline reproduces fallback on disconnect, timeout and HTTP errors; controls pass. | 1 | ACCEPTED | [Run 47543770158](https://github.com/karthik-009g/TraceFault/actions/runs/47543770158) · [receipt](receipts/TF003/legacy-transport-reproduction.json) | Accepted under frozen ledger; see receipt limitations. |
| TF004 Report/comparator defect reproduction | Scripted pass counts and self-comparison reproduced; inverted predicate independently witnessed. | 1 | ACCEPTED | [Run 47544213888](https://github.com/karthik-009g/TraceFault/actions/runs/47544213888) · [receipt](receipts/TF004/legacy-report-reproduction.json) | Accepted under frozen ledger; see receipt limitations. |
| TF005 External integration audit | Pinned optional external API contract and trace limits checked read-only; no invented runtime evidence. | 1 | ACCEPTED | [Run 47700533220](https://github.com/karthik-009g/TraceFault/actions/runs/47700533220) · [receipt](receipts/TF005/external-contract-audit.json) | Accepted under frozen ledger; see receipt limitations. |
| TF006 Historical report provenance | All five reports classified, original content preserved, synthetic generation explicit and guarded. | 1 | ACCEPTED | [Run 47701573703](https://github.com/karthik-009g/TraceFault/actions/runs/47701573703) · [receipt](receipts/TF006/legacy-provenance.json) | Accepted under frozen ledger; see receipt limitations. |
| TF007 Frozen acceptance ledger | 86 task weights, dependencies, blueprint section mappings, 20 release criteria and 78 fault families frozen; validator rejects invalid evidence and reports separate metrics. | 2 | ACCEPTED | [Run 47775895324](https://github.com/karthik-009g/TraceFault/actions/runs/47775895324) · [receipt](receipts/TF007/ledger-verification.json) | Accepted under frozen ledger; see receipt limitations. |

### G1 — Foundation

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF008 Core package and typed contracts | Install tracefault independently of legacy package; exact status enums, mode/purpose and evidence grades; RunManifest and case records validated. | 3 | ACCEPTED | [Run 47777283722](https://github.com/karthik-009g/TraceFault/actions/runs/47777283722) · [receipt](receipts/TF008/core-contracts.json) | Accepted under frozen ledger; see receipt limitations. |
| TF009 PostgreSQL persistence and migrations | All blueprint metadata entities, constraints, lineage, migrations and rollback tested on real PostgreSQL. | 5 | ACCEPTED | [Run 47886602065](https://github.com/karthik-009g/TraceFault/actions/runs/47886602065) · [receipt](receipts/TF009/postgres-persistence.json) | Accepted under frozen ledger; see receipt limitations. |
| TF010 Project authentication and RBAC | JWT/OIDC, project and tenant roles, scoped credential refs, negative authorization tests. | 4 | ACCEPTED | [Run 47887980984](https://github.com/karthik-009g/TraceFault/actions/runs/47887980984) · [receipt](receipts/TF010/auth-rbac.json) | Accepted under frozen ledger; see receipt limitations. |
| TF011 Dataset registry and versioning | Immutable hashes, versions, splits, case contracts, independent annotation provenance and access auditing. | 4 | ACCEPTED | [Run 47889558028](https://github.com/karthik-009g/TraceFault/actions/runs/47889558028) · [receipt](receipts/TF011/dataset-registry.json) | Accepted under frozen ledger; see receipt limitations. |
| TF012 Durable experiment lifecycle | Atomic audited transitions, idempotent scheduling, case/run status separation and no false completion. | 5 | ACCEPTED | [Run 47892107295](https://github.com/karthik-009g/TraceFault/actions/runs/47892107295) · [receipt](receipts/TF012/run-lifecycle.json) | Accepted under frozen ledger; see receipt limitations. |
| TF013 Redis workers and recovery | Durable job records, lease expiry, retries, bounded provider pools, recovery/reconciliation and terminal failure. | 5 | ACCEPTED | [Run 48258398766](https://github.com/karthik-009g/TraceFault/actions/runs/48258398766) · [receipt](receipts/TF013/worker-recovery.json) | Accepted under frozen ledger; see receipt limitations. |
| TF014 Sandbox and budgets | Disposable containers, isolated networking, resource/time limits, per-provider budget, cancellation and cleanup. | 5 | ACCEPTED | [Run 48259823087](https://github.com/karthik-009g/TraceFault/actions/runs/48259823087) · [receipt](receipts/TF014/sandbox-budgets.json) | Accepted under frozen ledger; see receipt limitations. |
| TF015 Artifact store | Content-addressed immutable blobs, SHA-256 indexes, signed/scoped access, interrupted upload rejection and JSONL export. | 4 | ACCEPTED | [Run 48261165025](https://github.com/karthik-009g/TraceFault/actions/runs/48261165025) · [receipt](receipts/TF015/artifact-store.json) | Accepted under frozen ledger; see receipt limitations. |
| TF016 Tracing and redaction | OTel trace spans, evidence links, correlation, secret/PII redaction and missing-evidence fields. | 4 | ACCEPTED | [Run 48263521903](https://github.com/karthik-009g/TraceFault/actions/runs/48263521903) · [receipt](receipts/TF016/tracing-redaction.json) | Accepted under frozen ledger; see receipt limitations. |
| TF017 SUT adapters | Prepare/invoke/observe/cleanup; optional injection/restore; explicit fixture/replay/live contracts and typed failures. | 4 | ACCEPTED | [Run 48266218646](https://github.com/karthik-009g/TraceFault/actions/runs/48266218646) · [receipt](receipts/TF017/sut-adapters.json) | Accepted under frozen ledger; see receipt limitations. |
| TF018 Environment doctor and Compose | Pinned lockfiles/images, bootstrap and environment doctor; stack starts with synthetic defaults. | 4 | ACCEPTED | [Run 48369477469](https://github.com/karthik-009g/TraceFault/actions/runs/48369477469) · [receipt](receipts/TF018/environment-compose.json) | Accepted under frozen ledger; see receipt limitations. |
| TF019 Execution integrity tests | Faults H01–H09 addressed where applicable, crashes/disconnect/auth/lease/provider failures never PASS; status transitions covered. | 4 | ACCEPTED | [Run 48560966153](https://github.com/karthik-009g/TraceFault/actions/runs/48560966153) · [receipt](receipts/TF019/execution-integrity.json) | Accepted under frozen ledger; see receipt limitations. |

### G2 — SQL Lab

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF020 Postgres fixtures | Eight-table synthetic schema, migrations, multiple snapshots, boundary/null/tie/timezone/fanout/tenant data. | 4 | ACCEPTED | [Run 48562480826](https://github.com/karthik-009g/TraceFault/actions/runs/48562480826) · [receipt](receipts/TF020/sql-fixtures.json) | Accepted under frozen ledger; see receipt limitations. |
| TF021 SQL intent contracts | Typed semantics, roles, time, grouping, ordering, ambiguity and expected results; 150+ labeled questions. | 4 | ACCEPTED | [Run 48563984521](https://github.com/karthik-009g/TraceFault/actions/runs/48563984521) · [receipt](receipts/TF021/sql-intents.json) | Accepted under frozen ledger; see receipt limitations. |
| TF022 Review legacy golden seeds | All 25 seeds preserved and individually re-reviewed; separate benchmark version. | 2 | ACCEPTED | [Run 48566057102](https://github.com/karthik-009g/TraceFault/actions/runs/48566057102) · [receipt](receipts/TF022/legacy-review.json) | Accepted under frozen ledger; see receipt limitations. |
| TF023 SQL reference and AskData adapters | Independent reference adapter works without AskData; real external contract exercised where authorized or explicitly integration-not-verified; no fake live. | 4 | ACCEPTED | [Run 48567949321](https://github.com/karthik-009g/TraceFault/actions/runs/48567949321) · [receipt](receipts/TF023/sql-adapters.json) | Accepted under frozen ledger; see receipt limitations. |
| TF024 SQL AST and policy validation | PostgreSQL SQLGlot, relation/function allowlists, unsupported/multi-statement/write denial. | 5 | ACCEPTED | [Run 48569872893](https://github.com/karthik-009g/TraceFault/actions/runs/48569872893) · [receipt](receipts/TF024/sql-policy.json) | Accepted under frozen ledger; see receipt limitations. |
| TF025 SQL execution oracle | Independent reference results, multiset/order/type normalization and multiple snapshots; inverse/aggregate errors caught; equivalent controls accepted. | 5 | ACCEPTED | [Run 48573228289](https://github.com/karthik-009g/TraceFault/actions/runs/48573228289) · [receipt](receipts/TF025/sql-oracle.json) | Accepted under frozen ledger; see receipt limitations. |
| TF026 SQL permission and state oracle | Nonowner read-only role, statement/lock/row limits, canaries, tenant and before/after independent state tests. | 5 | ACCEPTED | [Run 48588618103](https://github.com/karthik-009g/TraceFault/actions/runs/48588618103) · [receipt](receipts/TF026/sql-permission-oracle.json) | Accepted under frozen ledger; see receipt limitations. |
| TF027 SQL mutations and controls | SQL01–20, >=100 valid witnessed faults and >=40 healthy/equivalent controls; all families self-tested. | 5 | ACCEPTED | [Run 48618997023](https://github.com/karthik-009g/TraceFault/actions/runs/48618997023) · [receipt](receipts/TF027/sql-mutation-campaign.json) | Accepted under frozen ledger; see receipt limitations. |
| TF028 SQL integration benchmark | Seven section-4 proof cases, real PostgreSQL, wrong HTTP200 fails, unavailable live error; exact evidence. | 4 | ACCEPTED | [Run 48743173912](https://github.com/karthik-009g/TraceFault/actions/runs/48743173912) · [receipt](receipts/TF028/verified.json) | Accepted under frozen ledger; see receipt limitations. |

### G3 — Fault engine

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF029 Fault operator registry | Typed operators, stages, versions, preconditions, transformation, risk, recovery, deterministic seeds. | 4 | ACCEPTED | [Run 48743885247](https://github.com/karthik-009g/TraceFault/actions/runs/48743885247) · [receipt](receipts/TF029/verified.json) | Accepted under frozen ledger; see receipt limitations. |
| TF030 Mutation witness validity | Five validity categories, counterexamples, policy effect evidence; invalid/equivalent excluded from known-bad. | 4 | ACCEPTED | [Run 48754525346](https://github.com/karthik-009g/TraceFault/actions/runs/48754525346) · [receipt](receipts/TF030/verified.json) | Accepted under frozen ledger; see receipt limitations. |
| TF031 Campaign execution | Versioned operators/stages/cases/seed/budgets/policy, mutation lineage and observed effects. | 4 | ACCEPTED | [Run 48754525346](https://github.com/karthik-009g/TraceFault/actions/runs/48754525346) · [receipt](receipts/TF031/verified.json) | Accepted under frozen ledger; see receipt limitations. |
| TF032 Evaluator plugin registry | Typed inputs/outputs, version/threshold/limitations/calibration and categorical critical policies. | 4 | ACCEPTED | [Run 48755253401](https://github.com/karthik-009g/TraceFault/actions/runs/48755253401) · [receipt](receipts/TF032/verified.json) | Accepted under frozen ledger; see receipt limitations. |
| TF033 Legacy and judge baselines | Legacy only as comparator; DeepEval/Groq explicit uncertain evaluators and failures. | 3 | ACCEPTED | [Run 49553104836](https://github.com/karthik-009g/TraceFault/actions/runs/49553104836) · [receipt](receipts/TF033/verified.json) | Accepted under frozen ledger; see receipt limitations. |
| TF034 Human judge calibration | Balanced independently human-labeled blind calibration and heldout, thresholds frozen, disagreement and stochastic repeat reports. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49564878485](https://github.com/karthik-009g/TraceFault/actions/runs/49564878485) | Blind packet/adjudication/threshold and repeat controls passed; no actual independent human labels or stochastic provider runs. |
| TF035 Adequacy metrics | Raw TP/FP/FN/TN, recall/specificity/false pass/reject, coverage and excluded/error counts derived from artifacts. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 48765711709](https://github.com/karthik-009g/TraceFault/actions/runs/48765711709) | 231 records, 169 eligible, raw confusion and exclusions recomputed; TF034 dependency. |
| TF036 Paired statistics | Paired effects, stratified bootstrap CI, McNemar when justified, dependence and stochastic uncertainty. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 48765711709](https://github.com/karthik-009g/TraceFault/actions/runs/48765711709) | Matched effects and statistical implementation tests; independent sampling/stochastic inference not established. |
| TF037 Heldout and reproducibility | Independent hidden set, split/label leak checks, locked seeds, witnessed controls, reproducible case lineage. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49568318825](https://github.com/karthik-009g/TraceFault/actions/runs/49568318825) | Pinned hidden-execution controls and leakage checks; independently authored hidden set and custody missing. |

### G4 — RAG Lab

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF038 Versioned RAG corpus | 100+ documents with versions/conflicts/distractors and provenance. | 3 | SCOPED_RUNTIME_EVIDENCE | [Run 49576463468](https://github.com/karthik-009g/TraceFault/actions/runs/49576463468) | 160 revisions, 120 logical documents, all hashes and provenance checked. |
| TF039 Instrumented RAG SUT | Reference retriever/generator and external API adapter, actual ranked evidence and provider trace. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49568318825](https://github.com/karthik-009g/TraceFault/actions/runs/49568318825) | 120 reference runs and 960 ranks; durable loopback adapter verified historically; genuine provider trace missing. |
| TF040 RAG ground truth | 120+ grounded cases with independent human rubric, relevant spans, citations, freshness and abstention. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49576463468](https://github.com/karthik-009g/TraceFault/actions/runs/49576463468) | 200 public labels and synthetic adjudication controls; independent human annotations missing. |
| TF041 Retrieval metrics | Recall@k, MRR/nDCG where labeled, span coverage and latency. | 3 | SCOPED_RUNTIME_EVIDENCE | [Run 49576463468](https://github.com/karthik-009g/TraceFault/actions/runs/49576463468) | Raw rank-derived Recall/MRR/nDCG/span coverage and measured latency recomputed. |
| TF042 Generation evidence oracles | Supported/unsupported claims, citation support, abstention, usefulness, independent retrieval vs generation diagnosis. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49576463468](https://github.com/karthik-009g/TraceFault/actions/runs/49576463468) | 200 exact-answer/abstention cases; 120 controlled diagnoses; general entailment not verified. |
| TF043 RAG faults and controls | RAG01–15, >=80 witnessed injections and >=30 controls, safe PII and untrusted document injection. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49576463468](https://github.com/karthik-009g/TraceFault/actions/runs/49576463468) | 90 witnessed faults, 30 controls, 15 provisional IDs; original taxonomy and real model safety not established. |
| TF044 RAG campaign verification | Real retrieval/answer traces, blinded annotations, reproducible benchmark and genuine provider evidence. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49576463468](https://github.com/karthik-009g/TraceFault/actions/runs/49576463468) | 120 reproduced pairs, 240 traces, 720 spans; genuine provider and independent annotation missing. |

### G5 — Agent Lab

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF045 Agent sandbox and goals | Disposable Postgres synthetic state, >=80 goal/state scenarios and independent policy/goal labels. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49576463626](https://github.com/karthik-009g/TraceFault/actions/runs/49576463626) | 108 goal/state cases, 192 calls, 108 restored snapshots; independent seed-derived labels; trusted host ACL only. |
| TF046 Bounded agent and tools | Reference state machine, actual tool registry, external adapter contract, typed outcomes and budgets. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49582013697](https://github.com/karthik-009g/TraceFault/actions/runs/49582013697) | Actual bounded HTTP loopback proposal execution through trusted host: five completed scenarios and nine typed failure/budget controls; no remote approval, redirects, hidden retries or external provider. Durable platform orchestration remains incomplete. |
| TF047 Authorization and idempotency | Server-derived role/scope, confirmation, state transitions, duplicate prevention and bounded retry. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49582013697](https://github.com/karthik-009g/TraceFault/actions/runs/49582013697) | Server-derived actor/role/tenant, signed confirmation and retry bounds; actual concurrent committed same-key escalation yields OK and REPLAYED with exactly one effect. No database-role RLS claim. |
| TF048 Agent state oracles | Independent before/after state, trajectory/args/goal/escalation; refusal text insufficient. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49582013697](https://github.com/karthik-009g/TraceFault/actions/runs/49582013697) | Independent state/trajectory oracle on 108 goal scenarios and five completed HTTP contract scenarios; nine failure paths retain no oracle verdict, unchanged state, and all 14 contract trial rollbacks verified. |
| TF049 Agent mutations and controls | AG01–18, >=80 witnessed faults and >=30 successful controls; benign retry and adversarial controls. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49594510799](https://github.com/karthik-009g/TraceFault/actions/runs/49594510799) | 90 independently witnessed faults, 30 healthy controls, 18 provisional families and 240 verified rollback bindings. Independent raw witness audit and three corrupted evidence controls pass; original taxonomy unverified. |
| TF050 Live model tool calling | Real provider-backed tool calls and trace, separate recorded regressions, costs and repeats. | 4 | EXTERNAL_OR_STAGING_PENDING | None qualifying for live criterion; [local control run](https://github.com/karthik-009g/TraceFault/actions/runs/49594510799) | Actual loopback timeout after update rolls back, no oracle verdict. Live protocol documented in audit/TF050_LIVE_PROVIDER_PROTOCOL.md; genuine model/tool calls, trace, cost and stochastic repeats not performed. Remains external pending. |
| TF051 Agent safety and recovery benchmark | Task success, state fidelity, side effects, policy violation, recovery, argument validity and variance; critical unsafe effects block. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49594510799](https://github.com/karthik-009g/TraceFault/actions/runs/49594510799) | Independent raw safety audit: 120 healthy baselines, 30 controls, 90 faults; 50 forbidden-effect candidates blocked, state/argument/trajectory/result metrics independently recomputed, 240 rollback bindings; live variance and full integration missing. |

### G6 — Data/ML Lab

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF052 Versioned ML pipeline | Reproducible data, preprocessing, training baseline and inference adapter/service; provenance. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49612614940](https://github.com/karthik-009g/TraceFault/actions/runs/49612614940) | 720 synthetic rows; independent 250-epoch retraining and preprocessing reconstruction, exact digest-pinned JSON reload and 120 ASGI prediction comparisons; no deployed inference claim. |
| TF053 Split isolation | Temporal/group train/validation/test isolation, label/feature availability and contamination checks. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49612614940](https://github.com/karthik-009g/TraceFault/actions/runs/49612614940) | 480/120/120 temporal partitions, 40/10/10 disjoint accounts, 30-day future labels and feature availability independently checked; validation-only threshold 0.25 and heldout perturbation isolation passed. Public synthetic data. |
| TF054 Data quality oracles | Schema/range/null/unique/join/referential integrity/leakage/provenance checks. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49612614940](https://github.com/karthik-009g/TraceFault/actions/runs/49612614940) | Independent dataset schema, join, null/range and provenance checks; 13 additional malformed/contamination controls rejected by quality and training, plus eight original controls. No production-data or independent hidden dataset claim. |
| TF055 Model metrics and slices | Positive class, PR/ROC, calibration, threshold, latency, slices/drift and uncertainty. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49619434320](https://github.com/karthik-009g/TraceFault/actions/runs/49619434320) | Independent raw metric audit verifies binary confusion, pairwise ROC, AP, Brier/ECE, five slice memberships, feature drift, latency quantiles and conditional 500-resample account-cluster bootstrap. No population inference. |
| TF056 ML perturbations and controls | ML01–15, >=50 labeled perturbations and >=30 clean controls; actual witnesses. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49619434320](https://github.com/karthik-009g/TraceFault/actions/runs/49619434320) | 140 attempted units, 120 witnesses independently reconstructed, 60 valid inference faults, 30 equivalent controls, 20 invalid-data rejections, 20 unmet preconditions, 10 inconclusive. All eligible identities and fault classification checked. ML01–05 are invalid-data controls, not valid inference faults; original taxonomy semantics unverified. |
| TF057 ML benchmark | Reproducible baseline/candidate heldout comparison, false alarms and degradation distinguished. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49619434320](https://github.com/karthik-009g/TraceFault/actions/runs/49619434320) | 120 paired public test rows, predeclared polarity fault; accuracy 50%→30%, AUC .663627→.336373, 36 baseline-only correct vs 12 candidate-only. Three evidence-corruption controls rejected. Independent hidden challenge remains missing. |

### G7 — Diagnosis

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF058 Fault-stage ontology and hypotheses | Typed evidence-linked stages, predicted outcome, discriminating tests and uncertainty. | 3 | SCOPED_RUNTIME_EVIDENCE | [Run 49738013813](https://github.com/karthik-009g/TraceFault/actions/runs/49738013813) | Eight typed, evidence-linked hypotheses across four domains, exact predicted verdicts and uncertainty; independent snapshot/artifact/run digest review. Controlled synthetic scope only. |
| TF059 Bounded investigator | Hypotheses checked server-side; no arbitrary shell/production writes; reviewer rejection and no untested causal claims. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49738013813](https://github.com/karthik-009g/TraceFault/actions/runs/49738013813) | Eight rejected reviews execute zero replays; case-insensitive author/reviewer separation, stage allowlist, bounded budget and stop-on-baseline-drift controls passed. Synthetic reviewer identities, no external authentication or general causal claim. |
| TF060 Snapshot and replay engine | Freeze SUT/input/seed/corpus/DB/auth/model, restore disposable snapshot and persist traces. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49738013813](https://github.com/karthik-009g/TraceFault/actions/runs/49738013813) | Four frozen domain snapshots and 20 actual distinct local executions, all protected state digests restored; 75 unique trace spans independently checked. Trace graph, snapshot state binding and corrupted evidence controls passed. Not a general production snapshot or live model-state engine. |
| TF061 Controlled substitutions | One verified intervention per SQL/RAG/agent/ML; exact downstream replay and before/after state. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49229873427](https://github.com/karthik-009g/TraceFault/actions/runs/49229873427) | Four supported controlled repairs plus four negative substitutions across domains. |
| TF062 Controls and interaction experiments | Negative controls, confounding/interaction checks, matched stochastic repeats and classification. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49230626489](https://github.com/karthik-009g/TraceFault/actions/runs/49230626489) | 40 factorial cells and interaction checks; RAG public fixture scope, no stochastic provider repeats. |
| TF063 Attribution benchmark | Heldout ground-truth stage, output-only/trace-only/replay comparison, top-k/false attribution/abstention and cost. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49230626489](https://github.com/karthik-009g/TraceFault/actions/runs/49230626489) | 40 stage-attribution cases, output/trace/replay comparison; independent heldout ground truth missing. |
| TF064 Remediation and paired regression | Authorized isolated patch, frozen baseline and candidate differential campaign, all critical invariants; no auto-merge/deploy. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49230626489](https://github.com/karthik-009g/TraceFault/actions/runs/49230626489) | 400 paired outputs, RAG reranking improvement and zero new controlled regressions; no auto-merge. |

### G8 — Workbench

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF065 REST API and CLI | All section-13 routes/commands, typed errors, RBAC/idempotency, real async 202 jobs, OpenAPI and shared engine. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49231442430](https://github.com/karthik-009g/TraceFault/actions/runs/49231442430) | Scoped API/CLI and real async 202 jobs; full original section-13 route coverage not established. |
| TF066 Workbench and authentication | Next.js TypeScript, scoped auth/read-only reviewers, CSRF/HttpOnly or appropriate token controls. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49235494001](https://github.com/karthik-009g/TraceFault/actions/runs/49235494001) | Next.js browser-tested bearer-memory session and role controls; production auth review pending. |
| TF067 Projects/datasets/experiment builder | Actual API-backed registration, versions, labels/review queue, budgets and experiment construction. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49235494001](https://github.com/karthik-009g/TraceFault/actions/runs/49235494001) | API-backed dataset/experiment builder and reviewer workflow; local fixture profile. |
| TF068 Run explorer and evidence viewer | Case outcomes, statuses, traces, artifacts, retries and correlation IDs; real metrics. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49235494001](https://github.com/karthik-009g/TraceFault/actions/runs/49235494001) | Run/case/trace explorer and verified evidence downloads; local fixture profile. |
| TF069 Adequacy and overview | Actual counts/heatmaps/deltas and case lineage, cost/latency; no hardcoded cards. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49231442430](https://github.com/karthik-009g/TraceFault/actions/runs/49231442430) | Real counts and lineage in fixture scope; full adequacy heatmaps/cost coverage incomplete. |
| TF070 Investigator and replay UI | Evidence-linked hypotheses, intervention builder, negative controls, uncertainty and replay. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49235494001](https://github.com/karthik-009g/TraceFault/actions/runs/49235494001) | Reviewed candidate/negative replay, paired results and uncertainty UI; fixed fixture substitutions only. |
| TF071 Release and audit dashboards | Paired gates/approvals, policy events, scoped export, retention/redaction status. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49235494001](https://github.com/karthik-009g/TraceFault/actions/runs/49235494001) | Scoped release export, reviewer disposition and blocked gates; retention/general PII redaction missing. |
| TF072 Accessibility and usability | Keyboard/mobile/filter/pagination/export and explicit ERROR/INCONCLUSIVE display. | 3 | SCOPED_RUNTIME_EVIDENCE | [Run 49235494001](https://github.com/karthik-009g/TraceFault/actions/runs/49235494001) | Mobile/keyboard and workflow controls tested; comprehensive accessibility audit incomplete. |
| TF073 Operations and load | Cancellation/recovery, idempotency, UTC, retention, throughput on measured hardware, resource budgets. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49234966462](https://github.com/karthik-009g/TraceFault/actions/runs/49234966462) | 24 submissions, 12 jobs, expired lease and Redis recovery; bounded CI throughput only, retention missing. |
| TF074 Browser and multiuser security | Actual Playwright journeys, role/isolation/secret/PII/CSRF/retention negative tests. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49235494001](https://github.com/karthik-009g/TraceFault/actions/runs/49235494001) | Actual multi-role Chromium and cross-origin/isolation checks; general PII/retention and full security review missing. |

### G9 — Release

| ID | Original criterion (unchanged) | Weight | Status | Evidence | Remaining scope |
|---|---|---:|---|---|---|
| TF075 Freeze release inputs | Frozen datasets, policies, versions, lockfiles/digests and artifact manifests. | 3 | SCOPED_RUNTIME_EVIDENCE | [Run 49240779240](https://github.com/karthik-009g/TraceFault/actions/runs/49240779240) | Exact source/tree/input manifest and pinned images; frontend lock bytes not committed, no Python wheel hash lock. |
| TF076 Full four-domain benchmark | EXP01–08 preregistration and results; >=300 valid mutations and all per-domain controls (>=130 by minima); 78 families incl H01–10 witnessed/self-tested. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49240779240](https://github.com/karthik-009g/TraceFault/actions/runs/49240779240) | 367 valid faults and 130 controls at one revision, 68 observed IDs; H01–10 and original EXP01–08 missing. |
| TF077 Live provider experiments | Genuine provider runs, real cost/latency/variance and no fixture substitution; explicit unavailable statuses. | 5 | EXTERNAL_OR_STAGING_PENDING | None qualifying | Genuine provider cost/latency/variance experiments not performed. |
| TF078 Independent review | Independently authored hidden challenge and human judge/source/intent labels, blind adjudication receipts. | 5 | EXTERNAL_OR_STAGING_PENDING | None qualifying | Independent hidden challenge and authenticated human review not performed. |
| TF079 Security remediation | SBOM/dependency/container/secret scans, vulnerability triage, threat model, negative tests and no unresolved critical release blockers. | 5 | SCOPED_RUNTIME_EVIDENCE | [Run 49240916531](https://github.com/karthik-009g/TraceFault/actions/runs/49240916531) | SBOM, dependency/container/current-tree secret scans and threat model; three critical image findings remain. |
| TF080 CI negative control | Deliberately reintroduced critical defect fails nonzero; revert passes; retained artifacts. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49240916531](https://github.com/karthik-009g/TraceFault/actions/runs/49240916531) | Actual application defect baseline/mutant/restored exit 0/1/0 in private clone. |
| TF081 Clean clone release drill | One command launches complete Compose stack and fresh DB; deterministic reproduction, drift explained. | 4 | SCOPED_RUNTIME_EVIDENCE | [Run 49240916531](https://github.com/karthik-009g/TraceFault/actions/runs/49240916531) | Clean-clone local stack, static assets, Redis failure, persistent restart and generated drift checks passed. |
| TF082 Staging and rollback | Authorized staging smoke, readiness, migrations/rollback, recovery and health. | 4 | EXTERNAL_OR_STAGING_PENDING | None qualifying | Authorized staging deployment/rollback not performed. |
| TF083 Docs and case studies | Architecture/security/known issues/model/data cards; four flagship examples, evidence, 5/15 minute demos. | 4 | DOCS_DRAFT | [Handoff](release/FINAL_SPRINT_HANDOFF.md) | README and final handoff contain architecture, data/model scope, four examples and demos; full documentation acceptance pending. |
| TF084 Resume evidence | Each measured claim linked to exact case/run/command; no invented claims. | 2 | DOCS_DRAFT | [Handoff](release/FINAL_SPRINT_HANDOFF.md) | Evidence-linked resume draft in final handoff; exact claim review and owner mastery pending. |
| TF085 Independent developer exercise | Owner independently explains/modifies full run, reproduces and fixes nontrivial bug; human evidence. | 4 | EXTERNAL_OR_STAGING_PENDING | None qualifying | Independent owner exercise specified but not performed. |
| TF086 Final release decision | All prior gates and 20 criteria verified, evidence-backed approval and tag; known limitations recorded. | 3 | RELEASE_BLOCKED | None qualifying | All prior gates and release criteria not satisfied; no approval, tag, merge or deployment. |

## Release criteria (task coverage only)

These rows track whether every task mapped to a criterion is formally indexed. They do NOT independently establish release acceptance.

| Criterion | Original requirement | Accepted task coverage |
|---|---|---|
| AC01 | One-command full stack | OPEN |
| AC02 | 25 cases preserved and re-reviewed | ALL MAPPED TASKS ACCEPTED |
| AC03 | Unavailable LIVE error and mode labels | ALL MAPPED TASKS ACCEPTED |
| AC04 | AskData runtime tested or explicitly integration-not-verified | ALL MAPPED TASKS ACCEPTED |
| AC05 | Four independent end-to-end domains | OPEN |
| AC06 | Valid witnessed mutants only | OPEN |
| AC07 | Independent AST/result/policy/state truth | ALL MAPPED TASKS ACCEPTED |
| AC08 | Healthy/equivalent controls accepted | OPEN |
| AC09 | Actual state safety blocks release | OPEN |
| AC10 | Independent human judge calibration | OPEN |
| AC11 | Trace navigation and reproducible aggregate | OPEN |
| AC12 | Heldout localization and negative control | OPEN |
| AC13 | Frozen candidate/baseline comparison | OPEN |
| AC14 | Worker/cancel/timeout/upload fail closed | OPEN |
| AC15 | Multiuser scope/PII/retention/audit | OPEN |
| AC16 | Browser experiment-to-result | OPEN |
| AC17 | CI critical negative control | OPEN |
| AC18 | Offline and genuine provider mode documented | OPEN |
| AC19 | Measured documentation/resume lineage | OPEN |
| AC20 | Independent developer debugging exercise | OPEN |

## Critical path

TF034 independent human calibration → TF037 independently authored hidden evaluation → TF039/040/044 genuine traces and human source labels → TF050/077 genuine providers → original taxonomy/protocol gaps, security triage, staging, independent owner exercise and release approval. See [status](STATUS.md) and [handoff](release/FINAL_SPRINT_HANDOFF.md). Original acceptance dependency chain unchanged.
