# TF004 — historical report and SQL comparator reproduction

Implementation candidate only; acceptance requires actual run evidence.

Tests execute pinned legacy report functions into temporary directories, spy on self-comparisons, force an actual failed comparator result, inspect emitted JSON, and independently witness inverted-predicate behavior using an in-memory SQLite boundary fixture. SQLite is only a portable witness for this elementary comparison, not the PostgreSQL SQL Lab or a substitute for its integration tests.

The combined G0 audit must run TF003 again and execute five new TF004 unittest methods; actual counts and results must come from the logs. The report generator is unchanged. No external SUT or LLM calls. Outputs are historical defect evidence, not application quality or security measurements.
