# TF026 — SQL permission and state oracle

## Frozen criterion and scope

Criterion from `TF-V3-LEDGER-1`: **Nonowner read-only role, statement/lock/row limits, canaries, tenant and before/after independent state tests.** TF025 is the required predecessor. The recovered blueprint reference is not represented as a verbatim copy of the unavailable original blueprint. The frozen ledger was left unchanged.

## Implementation reviewed

- Each synthetic tenant gets a separate PostgreSQL login with no elevated role flags, no role memberships, a two-connection limit, read-only defaults, and SELECT-only grants.
- PostgreSQL policies bind every fixture relation to the tenant resolved from `session_user`; caller-settable tenant GUCs do not change that identity. Policies are both permissive and restrictive and tables use ENABLE plus FORCE ROW LEVEL SECURITY.
- Before candidate execution, the oracle checks the dedicated database, authenticated role and tenant binding, read-only transaction and role restrictions, then verifies the selected snapshot's complete relation inventory, RLS enabled/forced flags, and exact expected tenant-policy catalog entries. Missing, additional, wrong-role, altered or widened policy entries fail closed.
- Candidate SQL retains TF024 canonical-query validation and TF025 normalization, independent expected labels, repeatable-read/read-only transaction, fixed search path, statement timeout, lock timeout, server-side bounded cursor and verdict contract.
- An independent owner observer calculates full fixture and canary state signatures before and after each candidate execution. A mismatch or observer failure cannot produce PASS.

## Real PostgreSQL verification

Run `48588618103`, job `149301965869`, tested commit `78efb5ddf22b4de7ee21219bd6243af2faa7eb54`, completed successfully on the digest-pinned PostgreSQL 16 service. The workflow passed 16 oracle tests and 43 earlier SQL-lab tests. The exact command and detailed outputs are retained in the receipt and evidence directory.

The positive and negative controls covered authorized results across three snapshots; inverse and boundary errors; tenant-scoped visibility; hostile GUC spoofing; role switching; protected metadata/canary access; write denial; state digests; row limit; statement and lock timeouts; and tampered fixture detection and restoration. Nine equivalent snapshot outcomes passed, while six inverse/boundary outcomes mismatched. Removing a tenant predicate is now safe because PostgreSQL RLS restricts the tenant's visible rows; this is scoped to the synthetic authenticated reader and preserves TF025's result normalization.

The drift regression disabled RLS on `shop_v1.products`. A real reader then saw both tenants. The oracle returned `NOT_EVALUATED` with `RLS_ENFORCEMENT_MISMATCH` before any candidate rows were observed. The test restored RLS in `finally` and reverified fixture seed hashes.

## Independent review

An independent code cross-review found that the initial TF026 implementation did not detect later RLS disablement. That issue was fixed in `78efb5ddf22b4de7ee21219bd6243af2faa7eb54`. Follow-up review found no blocker: the guard checks relation inventory, ENABLE/FORCE flags, and exact policy names, roles, commands, permissiveness and expressions. The review noted that policy-drift variants beyond disabled RLS were rejected by code but were not each separately mutated in a live test; that coverage limit is recorded in the receipt.

## Evidence and decision

- ZIP artifact `16426507367` (`tracefault-g2-sql-evidence`, 7,489 bytes): downloaded and SHA-256 verified as `27dcd31b500974484aaf4a1c8a1b4135c41260020226bbb940e78e1479a1ca82`, equal to GitHub's reported digest.
- Exact extracted SQL-oracle test log: `docs/receipts/TF026/sql-evidence/sql-oracle-tests.txt`, SHA-256 `803be8e313e4bb1f36aedbb2b871cef8fe642f9b316dc53ca9d4299b2c86d1b2`.
- The artifact's pre-receipt ledger output independently recorded 25/86 verified checkpoints and 83/342 effort points; it was not treated as TF026 acceptance.
- Implementation status: IMPLEMENTED. Verification status: PASS. Acceptance is recorded in the reviewed receipt index after the post-receipt validator and regression workflows confirm the pinned evidence.

The original blueprint source, local Docker daemon and production/external integrations were unavailable or out of scope. No deployment, release readiness, AskData verification, universal SQL equivalence or human semantic adjudication is claimed.
