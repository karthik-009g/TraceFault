# TraceFault status — frozen ledger

The original V3 blueprint is authoritative. The frozen ledger defines 86 checkpoints, 10 gates, all 20 release criteria and 78 required fault families. No scope cut. The weights are relative planning effort points (1–5), not measured hours. The exact denominator is 342 points. Verified and accepted progress are derived from reviewed receipts by `python scripts/verify_blueprint_ledger.py`; do not manually edit percentages.

A verified checkpoint receives its entire weight only after evidence review; no partial credit. Gate acceptance requires all its checkpoints. The final release checklist also requires independent end-to-end verification; mapped task coverage is not a final release decision. Deployment stays NOT_READY until release approval; no implicit approval from arithmetic.

The six G0 receipts are grandfathered only through their pinned blob, exact tested commit, run/job, verified observations and artifact digest metadata. New receipts must provide exact criterion, tested SHA, command, execution mode, run/job, exit code, observations, evidence file hashes, limitations, and explicit review in the index. A validator cannot prove that arbitrary observations are truthful; independent log/artifact/semantic review remains mandatory. Artifact ZIP bytes in prior receipts were not independently hashed. TF007 candidate tests executed; the reviewed receipt is indexed. Final acceptance is computed by a follow-up verifier run. No G1 work in this batch.

Future changes to weights, task IDs or requirements require a versioned decision and old/new progress disclosure. The ledger is a planning allocation, not a claim that the same percentage of source code exists.
