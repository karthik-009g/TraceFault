# TF005 — External system integration contract audit

## Scope and boundary

TraceFault is a general-purpose, adapter-driven AI reliability platform. AskData is an optional external SQL integration and migration reference, not a dependency of the core or any reference lab. No change to AskData, no production requests, no credential use and no target code execution. The external contract is pinned to [Ask_Data commit 645eb08](https://github.com/karthik-009g/Ask_Data/tree/645eb08a7c7a51502293c8ad8efec71752299de1). A runtime result cannot be inferred from source inspection. A generic reference SQL SUT must be independently usable.

## Observed contract

All paths below derive from the pinned source, not live endpoint discovery.

| Operation | Source contract | TraceFault decision |
| --- | --- | --- |
| Backend liveness | GET /health, returns status ok | Reachability only; not readiness, SQL capability or model evidence |
| Login | POST /api/v1/auth/login, JSON organisation/email/password, bearer access_token; self-registration disabled | Provision synthetic employee through authorized operator; runtime token only, never in artifacts |
| SQL query | POST /api/v1/query, bearer employee, JSON question, route limit 20/minute | Preferred SQL adapter candidate; not the generic frontend chat wrapper |
| SQL response | generated_sql, columns, rows, execution_time; direct-answer branch can return empty SQL and zero duration | Validate types and explicit non-SQL outcome; do not assert executed SQL from field presence alone |
| Authorization | OAuth2 bearer, user lookup, employee role; 401/403/503 possible | Distinguish authentication setup, observed authorized denial and dependency failure |
| Application rejection | ValueError becomes HTTP 400 | Assess expected refusal only with correct identity and independent evidence |
| Frontend legacy chat | POST /api/chat with query, forwards user_query to /api/proxy/system-assistant/chat | Separate conversational contract, not proof of SQL execution |
| System assistant | POST /api/v1/system-assistant/chat, authenticated admin/employee, type/message/data/next_steps | Optional separate agent adapter, never conflate with SQL result schema |

## Evidence and trace limits

The SQL service selects organization-scoped permitted connections/tables. Agentic service performs generation, guardrails, schema checks, execution, repair and stores agentic trace information. The public SQL response exposes final SQL and returned rows/duration; it does not expose the full internal attempts, distinct executed SQL or independently observed DB state. Do not assert these based on final response. Capture request/response externally; mark unavailable spans and actual provider invocation UNVERIFIED. Any deeper instrumentation requires explicit team authorization and a disposable environment, using supported trace/export boundaries. Never read production audit storage or change the team repository.

## Future integration acceptance

- Generic adapter contract owns transport classification, auth context, version, capabilities, budgets and redaction; no AskData imports in core.
- Reference SQL SUT must run with no AskData credentials or access.
- AskData adapter uses only an explicitly configured, authorized test environment and scoped synthetic identities.
- Verify actual HTTP contract, DB rows, generated versus executed SQL where observable, and side-effect oracle against independent fixtures in G2.
- Unavailable integration: report SUT_UNAVAILABLE/NOT_EVALUATED; no fallback to fixture or synthetic success.
- This checkpoint is a static integration audit, not G2 runtime acceptance. No provider calls or live system safety claim.

The verification script checks the exact external Git commit/tree and independently compares file bytes against pinned blob hashes, then checks contract markers without importing target code. Missing or changed evidence fails closed.
