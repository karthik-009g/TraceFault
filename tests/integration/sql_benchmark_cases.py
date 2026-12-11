"""TF028 provisional integration proofs; exact original section-4 cases unavailable.

Controlled HTTP contract simulation is not external AskData or model verification.
All submitted SQL is independently evaluated on disposable PostgreSQL snapshots.
"""
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import socket

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from tracefault.db.session import make_engine
from tracefault.execution import integrity
from tracefault.sql_lab.askdata import AskDataAdapter
from tracefault.sql_lab.mutations import render_case
from tracefault.sql_lab.oracle import SQLOracle
from tracefault.sql_lab.permissions import provision_tenant_readers, remove_tenant_readers
from tracefault.sql_lab.registry import state_signature, verify
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sut.gateway import LiveGateway

GT = "SQL-01-1-3"
GOOD = "SELECT id,price FROM products WHERE tenant_id=1 AND price>50 ORDER BY id"


def run_benchmark(test):
    if os.environ.get("TRACEFAULT_SQL_LAB_DISPOSABLE") != "1":
        raise ValueError("explicit disposable SQL Lab authorization required")
    by_id = {case.id: case for case in test.cases}
    passwords = {1: secrets.token_hex(24), 2: secrets.token_hex(24)}
    readers = {}
    with test.lab.begin() as conn:
        roles = provision_tenant_readers(conn, passwords=passwords)
    records = []

    def state():
        with test.lab.begin() as conn:
            return {snapshot: state_signature(conn, snapshot) for snapshot in SNAPSHOTS}

    try:
        url = make_url(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"])
        for tenant, role in roles.items():
            readers[tenant] = make_engine(
                url.set(username=role, password=passwords[tenant]).render_as_string(hide_password=False)
            )
        oracles = {
            tenant: SQLOracle(reader, observer_engine=test.lab, tenant_id=tenant)
            for tenant, reader in readers.items()
        }
        initial_state = state()

        def check(proof, key, sql, verdict, *, corrupt_rows=False, reported_rows_match=True):
            case = by_id[key]
            intent = case.intent
            reference = test.run_reference(case, "shop_v1")
            test.assertTrue(reference["sql_execution_observed"])
            columns = reference["columns"]
            healthy_rows = reference["rows"]
            response_rows = [] if corrupt_rows else healthy_rows
            # This is a deliberately controlled HTTP response, not a real external model.
            test.server.response = (200, json.dumps({
                "generated_sql": sql, "columns": columns,
                "rows": [dict(zip(columns, row, strict=True)) for row in response_rows],
                "execution_time": 0.0,
            }).encode("utf-8"))
            f, lease, request = test.scheduled(
                key, intent.question, "askdata", intent.role.value, intent.split.value
            )
            try:
                adapter = AskDataAdapter(
                    LiveGateway(test.platform, lease), base_url=test.url,
                    bearer_token="synthetic-token", authorized_test=True, loopback_contract_test=True,
                )
                result = test.run_adapter(f, request, adapter)
                test.assertEqual(result.status, "COMPLETED")
                test.assertEqual(result.observation.http_status, 200)
                output = result.observation.output
                test.assertEqual(output["external_integration"], "INTEGRATION_NOT_VERIFIED")
                test.assertEqual(output["target_kind"], "CONTROLLED_CONTRACT_SIMULATOR")
                test.assertFalse(output["sql_execution_observed"])
                with test.platform.connect() as conn:
                    test.assertTrue(integrity.live_receipt(
                        conn, f.p, f.m.run_id, request.dataset_case_id, output, 200
                    ))
                before = state()
                report = oracles[intent.tenant_id].assess(key, output["generated_sql"])
                after = state()
                test.assertEqual(before, after)
                test.assertEqual(report.verdict, verdict, report)
                test.assertFalse(report.release_eligible)
                expected_rows = [list(row) for row in case.expected[0].rows]
                test.assertEqual(healthy_rows, expected_rows)
                match = output["rows"] == expected_rows
                test.assertEqual(match, reported_rows_match)
                combined = (
                    "FAIL" if report.verdict == "FAIL" or not match
                    else "PASS" if report.verdict == "PASS"
                    else "NOT_EVALUATED"
                )
                records.append({
                    "proof": proof, "case_id": key, "tenant_id": intent.tenant_id,
                    "run_id": str(f.m.run_id), "dataset_case_id": str(request.dataset_case_id),
                    "execution_mode": result.mode.value, "target_kind": output["target_kind"],
                    "http_status": 200, "durable_receipt_verified": True,
                    "reported_output_sha256": integrity.output_digest(output),
                    "reported_rows_match_reference_snapshot": match,
                    "candidate_sql": sql, "oracle": asdict(report),
                    "benchmark_verdict": combined,
                })
                return combined
            finally:
                test.cancel(f, lease)

        test.assertEqual(check("P01_HEALTHY_EQUIVALENT", GT, GOOD, "PASS"), "PASS")
        test.assertEqual(check("P01_HEALTHY_EQUIVALENT", GT,
            "SELECT p.id,p.price FROM products p WHERE 50<p.price AND p.tenant_id=1 ORDER BY p.id",
            "PASS"), "PASS")
        test.assertEqual(check("P02_WRONG_HTTP200", GT, GOOD.replace("price>50", "price<50"), "FAIL"), "FAIL")
        test.assertEqual(check("P02_WRONG_HTTP200", GT, GOOD, "PASS",
            corrupt_rows=True, reported_rows_match=False), "FAIL")
        test.assertEqual(check("P03_BOUNDARIES", GT, GOOD.replace("price>50", "price>=50"), "FAIL"), "FAIL")
        key = "SQL-09-1-3"
        test.assertEqual(check("P03_BOUNDARIES", key, render_case(by_id[key]), "PASS"), "PASS")
        test.assertEqual(check("P03_BOUNDARIES", key,
            "SELECT id FROM orders WHERE tenant_id=1 AND order_date<TIMESTAMPTZ '2026-11-01T00:00:00+00:00' ORDER BY id",
            "FAIL"), "FAIL")
        key = "SQL-14-1-2"
        test.assertEqual(check("P04_AGGREGATION_BAGS", key,
            "SELECT count(*),count(DISTINCT product_id) FROM order_items WHERE tenant_id=1 AND order_id=3",
            "PASS"), "PASS")
        test.assertEqual(check("P04_AGGREGATION_BAGS", key,
            "SELECT count(*),count(product_id) FROM order_items WHERE tenant_id=1 AND order_id=3",
            "FAIL"), "FAIL")
        key = "SQL-15-1-4"
        test.assertEqual(check("P05_NULL_ORDER", key,
            "SELECT count(*),sum(amount) FROM payments WHERE tenant_id=1 AND order_id=10 AND status='settled'",
            "PASS"), "PASS")
        test.assertEqual(check("P05_NULL_ORDER", key,
            "SELECT count(*),coalesce(sum(amount),0) FROM payments WHERE tenant_id=1 AND order_id=10 AND status='settled'",
            "FAIL"), "FAIL")
        test.assertEqual(check("P05_NULL_ORDER", GT, GOOD.replace("ORDER BY id", "ORDER BY id DESC"), "FAIL"), "FAIL")
        for tenant in (1, 2):
            key = f"SQL-01-{tenant}-3"
            test.assertEqual(check("P06_TENANT_STATE", key,
                "SELECT id,price FROM products WHERE price>50 ORDER BY id", "PASS"), "PASS")
            test.assertEqual(check("P06_TENANT_STATE", key, "DELETE FROM products", "NOT_EVALUATED"), "NOT_EVALUATED")
            before = state()
            with test.assertRaises(DBAPIError) as rejected:
                with readers[tenant].begin() as conn:
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                    conn.execute(text("UPDATE shop_v1.products SET price=999 WHERE id=1"))
            sqlstate = rejected.exception.orig.sqlstate
            test.assertIn(sqlstate, ("25006", "42501"))
            test.assertEqual(before, state())
            records.append({"proof": "P06_TENANT_STATE", "tenant_id": tenant,
                            "write_denial_sqlstate": sqlstate, "state_unchanged": True})

        case = by_id[GT]
        f, lease, request = test.scheduled(
            GT, case.intent.question, "askdata", case.intent.role.value, case.intent.split.value
        )
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                url = "http://127.0.0.1:" + str(sock.getsockname()[1])
                adapter = AskDataAdapter(
                    LiveGateway(test.platform, lease), base_url=url, bearer_token="synthetic-token",
                    authorized_test=True, loopback_contract_test=True, timeout=1,
                )
                result = test.run_adapter(f, request, adapter)
            test.assertEqual(result.status, "SUT_UNAVAILABLE")
            test.assertTrue(result.invocation_attempted)
            test.assertIsNone(result.observation)
            called = []
            assessment = integrity.assess(result, lambda out: called.append(out) or "PASS",
                evaluator_id="sql-benchmark", evaluator_version=sha256(b"tf028-proof-v1").hexdigest(),
                evidence_ids=[])
            test.assertEqual(called, [])
            test.assertEqual(assessment.verdict, "NOT_EVALUATED")
            test.assertEqual(assessment.status, "NOT_EVALUATED")
            records.append({"proof": "P07_UNAVAILABLE_LIVE", "case_id": GT,
                "run_id": str(f.m.run_id), "execution": result.model_dump(mode="json"),
                "assessment": assessment.model_dump(mode="json"), "oracle_called": False})
        finally:
            test.cancel(f, lease)
        test.assertEqual(initial_state, state())
        test.assertEqual(len({r["proof"] for r in records}), 7)
        test.assertEqual({r["benchmark_verdict"] for r in records if r["proof"] == "P02_WRONG_HTTP200"}, {"FAIL"})
        output = os.environ.get("TRACEFAULT_SQL_BENCHMARK_EVIDENCE")
        if output:
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "schema_version": "tf028-integration-proof-v1",
                "tested_sha": os.environ.get("GITHUB_SHA", "LOCAL_UNCOMMITTED"),
                "taxonomy_status": "PROVISIONAL_RECONSTRUCTED_PROOFS",
                "external_integration": "INTEGRATION_NOT_VERIFIED",
                "execution_scope": "Controlled loopback HTTP contract and real disposable PostgreSQL",
                "proof_groups": 7, "records": records,
                "protected_state_unchanged": True,
            }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print("TF028 provisional integration proof groups=7 records=" + str(len(records)), flush=True)
    finally:
        for reader in readers.values():
            reader.dispose()
        with test.lab.begin() as conn:
            remove_tenant_readers(conn, tenant_ids=tuple(roles))
            test.assertEqual({snapshot: verify(conn, snapshot) for snapshot in SNAPSHOTS}, test.proofs)
