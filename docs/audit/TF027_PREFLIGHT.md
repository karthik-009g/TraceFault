# TF027 preflight and taxonomy recovery

**Status: implementation authorized and in progress under the owner's versioned SQL taxonomy decision.** This record does not claim that the unavailable original blueprint or historical source bytes were independently recovered.

## Frozen requirement

`TF-V3-LEDGER-1` records TF027, “SQL mutations and controls,” as a five-point G2 checkpoint dependent on TF026, mapped to blueprint sections 4 and 15. Its criterion is: “SQL01–20, >=100 valid witnessed faults and >=40 healthy/equivalent controls; all families self-tested.” The frozen ledger lists SQL01 through SQL20; each requires an independent witness, healthy/equivalent control, evaluator self-test, and failure policy. The ledger is unchanged.

## Blueprint and taxonomy provenance

The attached `TraceFault_V3_Blueprint_Recovery.md` is a recovered reference, not the original full blueprint. The original `TRACEFAULT_V3_FULL_ENGINEERING_BLUEPRINT.md` is absent from the current repository and available local Git history. The owner reports that a recovered `03_ACCEPTANCE_AND_FAULTS.md` source contains SQL01–SQL18 and legacy SQL23–SQL26, but those source bytes are not present in this checkout and could not be independently inspected or hashed. No verbatim-original-source claim is made.

The owner supplied and explicitly authorized the operational SQL01–SQL20 mapping on 2026-12-10. SQL01–SQL18 are recorded as owner-reported recovered historical definitions. SQL19 and SQL20 are newly authorized operational mappings derived from legacy SQL23 and SQL24, respectively; they are not presented as recovered original V3 wording. SQL25 and SQL26 remain supplemental. INF19–INF22 remain separately classified and are excluded from SQL mutation counts. The complete provenance, rationale, limitations, compatibility rules, and per-family mapping are in [TF027_SQL_FAULT_TAXONOMY_v1.json](../taxonomies/TF027_SQL_FAULT_TAXONOMY_v1.json).

## Existing implementation and evidence

- TF021 contains 168 deterministic synthetic questions (160 answerable and eight clarification cases), three snapshot expectations, an independent Python label generator, and static SQL witnesses in `label_witness.py`.
- TF024's parser validates SQL syntax, relations, columns, and permitted operations. TF025 independently compares real PostgreSQL results with frozen labels. TF026 executes through tenant-specific read-only PostgreSQL roles with forced RLS, statement and lock timeouts, row limits, canaries, and before/after state verification.
- TF025 and TF026 receipts do not claim TF027 mutation totals. The new campaign must independently activate each counted mutation, cross-check all witnesses, and exclude equivalent, denied, duplicate, and non-activated candidates.

## Implementation and verification plan

1. Freeze the authorized taxonomy as a versioned record without modifying the ledger.
2. Generate deterministic family-specific candidates from existing synthetic case inputs and bind each count identity to the per-snapshot canonical SQL hashes; equivalent raw variants that canonicalize to the same query count once.
3. Cross-check healthy baselines against both the independent Python labels and static SQL witnesses; execute baselines, mutations, and controls against all three real PostgreSQL snapshots under the TF026 tenant reader.
4. Count a valid fault only when actual PostgreSQL output differs from the independent label, the oracle returns FAIL, execution is policy-allowed and read-only, protected state is identical before and after, and the mutation identity is unique. Snapshot outcomes are evidence for one instance, not separate counts.
5. Verify tenant-predicate omission and cross-tenant UNION under RLS as equivalent controls; verify hallucinated identifiers, destructive SQL, and supplemental multi-statement inputs fail closed. Independently demonstrate PostgreSQL rejects a restricted-reader write.
6. Require at least 100 valid unique instances, at least 40 healthy/equivalent controls, and self-tests for all 20 families. Keep SQL25/26 and INF19–22 outside that denominator.
7. Upload the deterministic per-instance evidence artifact, review its hashes and actual CI results, then record the checkpoint receipt and rerun the frozen ledger validator.

## Environment and acceptance state

The local workspace is `C:\TraceFault` on `engineering/tracefault-v3`, at the accepted TF026 evidence commit `7b4653ed3177828041942d9bc7c63ca0e57d21f9`. The prior G2 CI provides the actual PostgreSQL 16 integration environment. The local Python command currently cannot import `pydantic`, and the local Docker daemon is unavailable; no system software has been installed. CI, rather than a mocked or synthetic fallback, must provide the real PostgreSQL acceptance evidence.

TF027 remains unaccepted until its frozen criterion is fully evidenced, independently reviewed, receipted, pushed to the development branch, and the applicable remote workflows pass.
