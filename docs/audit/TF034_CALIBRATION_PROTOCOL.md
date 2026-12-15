# TF034 independent calibration procedure

Status: synthetic machinery only; actual independent human calibration not performed.

1. A trusted external custodian supplies a balanced, group-disjoint calibration and holdout set, retains the private mapping and a random 32-byte nonce outside developer access, and pins the private mapping and rubric digests.
2. Two separately authenticated reviewers receive only the blind packet (prompt, expected and actual output, opaque ID); neither sees model scores, split or other reviewer labels. They independently record a BAD, HEALTHY or INCONCLUSIVE verdict and rationale. A distinct authenticated adjudicator resolves disagreements without access to model scores.
3. Freeze adjudicated labels and exact evaluator/rubric identities. Record all actual attempts, including errors, with unique repeat IDs, seeds and independently checked raw evidence digests. Use only calibration attempts to select the threshold from a preregistered grid. Pin the threshold record externally before obtaining holdout attempts.
4. Evaluate heldout attempts without threshold refitting. Report class balance, disagreements, exclusions, coverage, confusion counts, repeat variability and threshold-crossing disagreements. A failed attempt prevents case-level categorical assessment.
5. Record reviewer independence, temporal custody, source and raw score authenticity externally. Synthetic role identifiers and repeated fixture scores do not establish human review or provider stochastic uncertainty. The minimum of two labels per class per split is a machinery test floor, not an adequately powered independent benchmark.

No critical release policy may be overridden by a calibrated advisory score. No hidden inputs, reviewer identities or raw private mappings should be committed to a public repository. The frozen ledger still requires real independent human evidence.
