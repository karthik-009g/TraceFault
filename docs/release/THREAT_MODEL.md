# TraceFault V3 — local release threat model (candidate)

Status: BLOCKED for public deployment. Scope is the synthetic control plane and
disposable domain labs. This is a technical threat assessment, not independent
penetration testing or a release approval.

## Assets and boundaries

PostgreSQL owns tenant/project roles, sealed datasets, jobs/leases, evaluation
outcomes, hypotheses, review decisions and artifact identities. Redis carries
delivery hints only. The private, project-scoped content-addressed filesystem
verifies size, mode and digest on reads. The Next.js export is same-origin and
bearer-only; tokens remain in memory. Its inline-bootstrap CSP is not a
production CSP. SQL uses restricted readers and forced RLS; agent ACLs are
enforced in trusted host code. All domain labs use disposable/public synthetic
data. The workbench executes a separate bounded fixture profile, not the four
live domains.

| Threat | Present controls / evidence | Unresolved release work |
|---|---|---|
| Cross-tenant read/write, ID substitution | DB-derived RBAC and scoped foreign keys; hidden-split rules; API/browser denials | Independent adversarial review; live tenant separation |
| False PASS on transport or oracle error | Typed outcomes; fail-closed integrity and evidence checks; negative-control drill | Original H01–10 taxonomy and hidden cases |
| Unauthorized replay or gate approval | Frozen plan hashes, distinct reviewer, allowlisted fixture substitutions, blocked release gate | Real provider interventions and external decision authority |
| Duplicate job or stale worker | Durable leases, idempotency, Redis hint coalescing; expired-lease recovery | Sustained load, failover and multi-host testing |
| Secret exposure | Bearer-only API, no token storage, credential metadata only, trace allowlist; current-tree scan candidate | All-branch/history scanning, production secret store, rotation and revocation |
| CSRF/XSS | Cross-origin mutation denial; React escaping and local CSP | Production CSP, full browser security review, trusted proxy origin policy |
| Artifact data exposure | Scoped read, signed tickets, digest verification | General PII classification/redaction, retention/deletion, backups |
| Provider SSRF / unsafe actions | Bounded local profiles; no arbitrary URLs from workbench; fenced adapters and sandbox limits | Approved external endpoints, network egress and abuse tests |
| Dependency/container compromise | Python version lock, frontend lock checksum, pinned images, isolated scanner | Wheel hashes, committed frontend lock, signed provenance, vulnerability remediation |
| Resource exhaustion | Bounded cases, artifacts, queue attempts, synthetic budgets | Edge request-body limits, sustained concurrency, tenant quotas, disk alerts |
| Tampered evidence | Same-commit input manifest, witness reclassification and artifact hashes | Independent custody, long-term archival, authenticated final reviewer |

## Scan protocol

Trivy 0.77.0 is pinned to the official GHCR image digest
6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
(source: https://github.com/aquasecurity/trivy/pkgs/container/trivy).
The scanner has no Docker socket, provider credentials or writable source.
Only the initial vulnerability database fetch uses network access.
Vulnerability and SBOM outputs are retained; raw secret matches and the
generated disposable canary key are not exported. No finding is ignored.

## Decision

Completed scanning is not security acceptance. Incomplete scans, unresolved
high/critical findings, retention/PII gaps, unverified independent review,
live provider gaps and unapproved staging remain blockers. No public release,
deployment or tag is authorized.

## Local ingress correction

Clean-clone run 49239944799 showed a healthy in-container API and worker but failed to connect from the host. Docker internal-only bridge port publication can be suppressed on recent Engine versions (https://github.com/moby/moby/discussions/53256). API alone is now connected to a separate bridge, with the port still bound to 127.0.0.1. PostgreSQL, Redis, bootstrap and worker stay internal. This permits API network egress and is strictly a local synthetic profile; production egress policy remains a blocker. The host port and data-service network membership are tested explicitly. Verification pending.
