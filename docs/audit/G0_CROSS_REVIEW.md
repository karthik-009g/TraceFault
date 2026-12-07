# G0 cross-review before G1

Reviewed engineering head `b60565a76ab02c730e7528654c55c45128ffc53c` against original V3 sections 0, 17, 18 and 20 and the frozen ledger. G0 is historical audit, not the new product.

| Checkpoints | Reviewed GitHub run | Direct log observations |
| --- | --- | --- |
| TF001–002 | 47560844164 | 54 tracked files, clean checkout, 13 tests |
| TF003 | 47543770158 | 8 tests, pinned legacy import |
| TF004 | 47544213888 | 13 tests; comparator false pass; scripted 25 and 30 pass records |
| TF005 | 47700533220 | 16 source blobs, 17 static markers; runtime unverified |
| TF006 | 47701573703 | 5 reports classified; content preservation and overwrite guard |
| TF007 | 47775895324 | 16 ledger tests; 342 points, six prior verified tasks |

All six run records report completed/success and exact indexed head SHA; corresponding job logs were inspected. No artifact ZIP was independently downloaded. AskData remains a read-only external audit example, and its real runtime is not verified. Legacy baseline defects remain present in the frozen compatibility code; correcting V3 execution semantics is G1 work.

Hardening: pin ledger blob and total independently of the TF007 receipt and reject in-memory weight redistribution/criterion weakening. No task weight, requirement, or accepted receipt changes. Fresh full G0 execution is required on this candidate before starting TF008.

The section-level crosswalk is a planning map rather than a proof that every future detailed requirement is implemented; use the original blueprint at each gate. Human/external evidence and final acceptance still require semantic review, not just a valid receipt structure.
