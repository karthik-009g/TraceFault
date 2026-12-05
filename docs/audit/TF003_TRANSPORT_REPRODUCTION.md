# TF003 — legacy transport defect reproduction

**State at authoring:** reproduction tests implemented; execution evidence pending. No gate or task acceptance.

The historical transport audit runs the exact legacy revision `11ab67fefc43df537fd43de9f78e8fd97a5fed74` against HTTPX MockTransport. It never connects to AskData or any model provider. The archived legacy client and SQL comparator blobs are checked against the pinned commit before import.

Eight unittest methods exercise health/page connection failures, query/raw-query failure handling, 408/504 fallback, explicit fixture isolation, and unaffected HTTP response controls. Several methods contain multiple subtests. Green means the historical bug was reproduced, not that legacy behavior is acceptable.

Expected evidence: exact candidate SHA, legacy SHA, source blob hashes, Python and dependency versions, import-path proof, actual unittest output, workflow outcome and artifact reference. Do not accept TF003 until the actual logs are inspected; TF004, the report generator defects, remains separate. Do not accept G0 based on this test suite.

The workflow is verification only. The test source is committed normally; no workflow writes repository files or commits.
