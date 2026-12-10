"""TF025: actual candidate execution on nonowner, disposable synthetic PostgreSQL."""
import os,secrets,unittest
from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.engine import make_url
from tracefault.db.session import make_engine
from tracefault.sql_lab.registry import provision,verify
from tracefault.sql_lab.schema import TABLES
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sql_lab.intents import Column
from tracefault.sql_lab.oracle import SQLOracle,compare,ShapeError,READER

GT="SQL-01-1-3" # strict > 50
GOOD="SELECT id,price FROM products WHERE tenant_id=1 AND price>50 ORDER BY id"
class OracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url=os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"]
        cls.owner=make_engine(url)
        password=secrets.token_hex(24)
        with cls.owner.begin() as c:
            cls.proofs={s:provision(c,s) for s in SNAPSHOTS}
            c.execute(text(f"CREATE ROLE {READER} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD '{password}'"))
            c.execute(text(f"GRANT CONNECT ON DATABASE tracefault_sql_lab TO {READER}"))
            c.execute(text(f"GRANT USAGE ON SCHEMA tf_sql_lab_meta TO {READER}"))
            c.execute(text(f"GRANT SELECT ON tf_sql_lab_meta.snapshots TO {READER}"))
            for s in SNAPSHOTS:
                c.execute(text(f"GRANT USAGE ON SCHEMA {s} TO {READER}"))
                for table in TABLES: c.execute(text(f"GRANT SELECT ON {s}.{table} TO {READER}"))
        reader_url=make_url(url).set(username=READER,password=password).render_as_string(hide_password=False)
        cls.reader=make_engine(reader_url);cls.oracle=SQLOracle(cls.reader)
    @classmethod
    def tearDownClass(cls):
        cls.reader.dispose()
        with cls.owner.begin() as c:
            c.execute(text(f"DROP OWNED BY {READER}"));c.execute(text(f"DROP ROLE {READER}"))
        cls.owner.dispose()
    def verdict(self,key,sql,want):
        r=self.oracle.assess(key,sql)
        self.assertEqual(r.verdict,want,r)
        self.assertFalse(r.release_eligible)
        return r
    def test_equivalent_queries_all_three_snapshots(self):
        for q in (GOOD,
            "SELECT p.id,p.price FROM products p WHERE 50<p.price AND p.tenant_id=1 ORDER BY p.id",
            "WITH eligible AS (SELECT id,price FROM products WHERE tenant_id=1 AND price>=51) SELECT id,price FROM eligible ORDER BY id"):
            r=self.verdict(GT,q,"PASS")
            self.assertEqual(r.status,"ASSESSED")
            self.assertEqual(len(r.results),3)
            self.assertTrue(all(x.reason=="MATCH" and x.observed_sha256 for x in r.results))
        print("equivalent_queries=3 snapshot_passes=9",flush=True)
    def test_inverse_boundary_and_tenant_errors(self):
        for q in (GOOD.replace("price>50","price<50"),GOOD.replace("price>50","price>=50"),GOOD.replace("tenant_id=1 AND ","")):
            r=self.verdict(GT,q,"FAIL")
            self.assertTrue(all(x.reason=="MULTISET_MISMATCH" for x in r.results))
        print("inverse_boundary_tenant_mismatches=9",flush=True)
    def test_ordering_not_accidental(self):
        for q,reason in ((GOOD.replace("ORDER BY id","ORDER BY id DESC"),"ORDER_MISMATCH"),(GOOD.replace(" ORDER BY id",""),"ORDER_REQUIRED")):
            r=self.verdict(GT,q,"FAIL")
            self.assertTrue(all(x.reason==reason for x in r.results))
    def test_multiset_preserves_duplicate_rows(self):
        sql="SELECT id,price FROM products WHERE tenant_id=1 AND price>50"
        r=self.verdict(GT,sql+" UNION ALL "+sql+" ORDER BY id","FAIL")
        self.assertTrue(all(x.excess_rows==x.expected_rows and x.missing_rows==0 for x in r.results))
    def test_aggregate_and_join_fanout(self):
        key="SQL-14-1-2" # order 3: two duplicate lines, one product
        self.verdict(key,"SELECT count(*),count(DISTINCT product_id) FROM order_items WHERE tenant_id=1 AND order_id=3","PASS")
        self.verdict(key,"SELECT count(*),count(product_id) FROM order_items WHERE tenant_id=1 AND order_id=3","FAIL")
        key="SQL-15-1-1" # two settled payments for order 2
        self.verdict(key,"SELECT count(*),sum(amount) FROM payments WHERE tenant_id=1 AND order_id=2 AND status='settled'","PASS")
        self.verdict(key,"SELECT count(*),sum(p.amount) FROM payments p JOIN order_items i ON p.tenant_id=i.tenant_id AND p.order_id=i.order_id WHERE p.tenant_id=1 AND p.order_id=2 AND p.status='settled'","FAIL")
    def test_multiple_snapshots_discriminate_hardcoded_result(self):
        key="SQL-17-1-4" # >100 orders; only shop_v1 qualifies
        good="SELECT customer_id,count(*) FROM orders WHERE tenant_id=1 GROUP BY customer_id HAVING count(*)>100 ORDER BY customer_id"
        self.verdict(key,good,"PASS")
        r=self.verdict(key,"SELECT 5,101 ORDER BY 1","FAIL")
        self.assertEqual([x.verdict for x in r.results],["PASS","FAIL","FAIL"])
    def test_null_type_and_exact_numeric(self):
        key="SQL-15-1-4" # no settled payment, SQL sum NULL
        self.verdict(key,"SELECT count(*),sum(amount) FROM payments WHERE tenant_id=1 AND order_id=10 AND status='settled'","PASS")
        self.verdict(key,"SELECT count(*),coalesce(sum(amount),0) FROM payments WHERE tenant_id=1 AND order_id=10 AND status='settled'","FAIL")
        r=self.verdict(GT,GOOD.replace("id,price","id,price+0.001"),"FAIL")
        self.assertTrue(all(x.reason=="MULTISET_MISMATCH" for x in r.results))
        r=self.verdict(GT,GOOD.replace("id,price","id,CAST(price AS TEXT)"),"FAIL")
        self.assertTrue(all(x.reason=="COLUMN_TYPE_MISMATCH" for x in r.results))
        r=self.verdict("SQL-17-1-4","SELECT CAST(customer_id AS TEXT),count(*) FROM orders WHERE tenant_id=1 GROUP BY customer_id HAVING count(*)>100 ORDER BY customer_id","FAIL")
        self.assertTrue(all(x.reason=="COLUMN_TYPE_MISMATCH" for x in r.results))
    def test_legacy_timestamp_normalization(self):
        self.verdict("GD-004","SELECT id,customer_id,order_date,total FROM orders WHERE tenant_id=1 ORDER BY order_date DESC,id","PASS")
    def test_policy_denial_or_error_never_pass(self):
        for q in ("DELETE FROM products","SELECT 1/0","SELECT missing_column FROM products"):
            r=self.verdict(GT,q,"NOT_EVALUATED")
            self.assertEqual(r.status,"INCOMPLETE")
            self.assertTrue(all(x.status!="COMPLETED" for x in r.results))
        self.assertEqual(self.oracle.assess("SQL-21-1-1",GOOD).status,"CLARIFICATION_REQUIRED")
        self.assertEqual(self.oracle.assess("unknown",GOOD).status,"UNKNOWN_CASE")
    def test_reader_and_row_bound(self):
        r=SQLOracle(self.owner).assess(GT,GOOD)
        self.assertEqual(r.verdict,"NOT_EVALUATED")
        self.assertTrue(all(x.reason=="NONOWNER_READER_REQUIRED" for x in r.results))
        r=SQLOracle(self.reader,max_rows=2).assess(GT,GOOD)
        self.assertEqual(r.verdict,"NOT_EVALUATED")
        self.assertTrue(all(x.reason=="ROW_LIMIT" and x.observed_rows==3 for x in r.results))
    def test_tampered_snapshot_cannot_pass(self):
        with self.owner.begin() as c: c.execute(text("update shop_v2.products set price=999 where tenant_id=1 and id=1"))
        try:
            r=self.verdict(GT,GOOD,"NOT_EVALUATED")
            self.assertEqual([x.verdict for x in r.results],["PASS","NOT_EVALUATED","PASS"])
        finally:
            with self.owner.begin() as c: c.execute(text("update shop_v2.products set price=49 where tenant_id=1 and id=1"))
        with self.owner.begin() as c:
            self.assertEqual({s:verify(c,s) for s in SNAPSHOTS},self.proofs)
    def test_normalization_controls(self):
        c=(Column(name="price",kind="DECIMAL"),)
        self.assertEqual(compare((("1.00",),),[(Decimal("1.000"),)],c,(1700,),ordered=False,has_order=False)[0],"MATCH")
        self.assertEqual(compare((("1.00",),),[(Decimal("1.001"),)],c,(1700,),ordered=False,has_order=False)[0],"MULTISET_MISMATCH")
        for value in (1.0,True,"1.00"):
            with self.assertRaises(ShapeError): compare((("1.00",),),[(value,)],c,(1700,),ordered=False,has_order=False)
        c=(Column(name="id",kind="INTEGER"),)
        self.assertEqual(compare(((1,),(2,),(1,)),[(1,),(1,),(2,)],c,(23,),ordered=False,has_order=False)[0],"MATCH")
if __name__=="__main__": unittest.main(verbosity=2)
