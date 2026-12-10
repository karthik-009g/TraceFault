"""TF020: actual PostgreSQL fixture migration and discriminating data witnesses."""
import json,os,unittest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tracefault.db.session import make_engine
from tracefault.sql_lab.schema import TABLES
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sql_lab.registry import provision,verify,expected_digest

class SQLFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=make_engine(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"])
        with cls.engine.begin() as c:
            if c.scalar(text("select current_database()"))!="tracefault_sql_lab": raise RuntimeError("dedicated lab required")
            print("sql_lab_postgres="+c.scalar(text("select version()")),flush=True)
            cls.manifests=[provision(c,s) for s in SNAPSHOTS]
            print("sql_lab_manifests="+json.dumps(cls.manifests,sort_keys=True),flush=True)
    @classmethod
    def tearDownClass(cls): cls.engine.dispose()
    def query(self,sql,params=None):
        with self.engine.connect() as c: return c.execute(text(sql),params or {}).all()
    def test_eight_tables_and_three_distinct_snapshots(self):
        self.assertEqual(len({m["seed_sha256"] for m in self.manifests}),3)
        for m in self.manifests:
            self.assertEqual(set(m["row_counts"]),set(TABLES))
            self.assertTrue(all(n>0 for n in m["row_counts"].values()))
            self.assertEqual(m["seed_sha256"],expected_digest(m["snapshot"]))
    def test_idempotent_provision_and_search_path(self):
        with self.engine.begin() as c:
            before=c.scalar(text("show search_path"))
            self.assertEqual([provision(c,s) for s in SNAPSHOTS],self.manifests)
            self.assertEqual(c.scalar(text("show search_path")),before)
    def test_price_boundaries_nulls_and_ties(self):
        for s in SNAPSHOTS:
            self.assertEqual(self.query(f"select price from {s}.products where tenant_id=1 and id<=4 order by id"),[(49,),(50,),(51,),(None,)])
            self.assertEqual(self.query(f"select count(*) from {s}.products where tenant_id=1 and price=51"),[(2,)])
            self.assertEqual(self.query(f"select count(*)-count(commission) from {s}.employees where tenant_id=1"),[(1,)])
            self.assertEqual(self.query(f"select count(*) from {s}.products where tenant_id=1"),[(13,)])
    def test_utc_quarter_boundaries(self):
        q="select id from shop_v1.orders where tenant_id=1 and id<=12 and order_date>=timestamptz '2026-07-01 00:00+00' and order_date<timestamptz '2026-10-01 00:00+00' order by id"
        self.assertEqual(self.query(q),[(2,),(3,),(4,),(5,),(6,),(7,),(10,),(11,)])
        self.assertEqual(self.query("select count(*) from shop_v1.orders where tenant_id=1 and order_date=timestamptz '2026-07-01 00:00+00'"),[(2,)])
    def test_local_timezone_changes_day(self):
        self.assertEqual(self.query("select id,(order_date at time zone 'Asia/Kolkata')::date::text from shop_v1.orders where tenant_id=1 and id in (5,6) order by id"),[(5,"2026-09-30"),(6,"2026-10-01")])
    def test_fanout_and_duplicate_bag(self):
        self.assertEqual(self.query("select count(*),count(distinct order_id),sum(quantity*unit_price),sum(unit_price) from shop_v1.order_items where tenant_id=1 and order_id in (2,3)"),[(4,2,249,199)])
        self.assertEqual(self.query("select product_id,quantity,unit_price from shop_v1.order_items where tenant_id=1 and order_id=3"),[(1,1,49),(1,1,49)])
        self.assertEqual(self.query("select count(*) from shop_v1.order_items i join shop_v1.payments p using(tenant_id,order_id) where i.tenant_id=1 and i.order_id=2"),[(4,)])
    def test_zero_order_customer_and_status(self):
        self.assertEqual(self.query("select c.id from shop_v1.customers c left join shop_v1.orders o on (c.tenant_id,c.id)=(o.tenant_id,o.customer_id) where c.tenant_id=1 and o.id is null"),[(3,)])
        self.assertEqual(self.query("select status from shop_v1.orders where tenant_id=1 and id in (4,8,10) order by id"),[("cancelled",),("refunded",),("pending",)])
    def test_cross_tenant_join_and_composite_fk(self):
        self.assertEqual(self.query("select count(*) from shop_v1.orders o join shop_v1.customers c on o.customer_id=c.id where o.tenant_id=1 and o.id=2"),[(2,)])
        self.assertEqual(self.query("select count(*) from shop_v1.orders o join shop_v1.customers c on (o.tenant_id,o.customer_id)=(c.tenant_id,c.id) where o.tenant_id=1 and o.id=2"),[(1,)])
        with self.engine.begin() as c:
            with self.assertRaises(IntegrityError):
                with c.begin_nested(): c.execute(text("update shop_v1.orders set customer_id=7 where tenant_id=1 and id=2"))
            verify(c,"shop_v1")
    def test_threshold_changes_across_snapshots(self):
        self.assertEqual([self.query(f"select count(distinct order_id),count(*) from {s}.order_items where tenant_id=1 and order_id between 100 and 200")[0] for s in SNAPSHOTS],[(101,202),(100,200),(99,198)])
    def test_payment_and_refund_lineage(self):
        self.assertEqual(self.query("select count(*),sum(amount) from shop_v1.payments where tenant_id=1 and order_id=2"),[(2,151)])
        self.assertEqual(self.query("select sum(r.amount) from shop_v1.refunds r join shop_v1.payments p on (r.tenant_id,r.payment_id)=(p.tenant_id,p.id) where p.tenant_id=1 and p.order_id=8"),[(5,)])
    def test_snapshot_tamper_detected_and_rollback_restores(self):
        with self.engine.connect() as c:
            tx=c.begin()
            c.execute(text("update shop_v1.products set price=999 where tenant_id=1 and id=1"))
            with self.assertRaises(ValueError): verify(c,"shop_v1")
            self.assertEqual(verify(c,"shop_v2"),self.manifests[1])
            tx.rollback()
        with self.engine.begin() as c: self.assertEqual(verify(c,"shop_v1"),self.manifests[0])
    def test_unknown_snapshot_rejected(self):
        with self.engine.begin() as c:
            with self.assertRaises(ValueError): provision(c,"public")
            with self.assertRaises(ValueError): provision(c,"shop_v1;DROP SCHEMA public")
    def test_unregistered_schema_never_overwritten(self):
        # Transactional deletion of metadata simulates an unregistered existing
        # schema, without changing a committed snapshot.
        with self.engine.connect() as c:
            tx=c.begin()
            c.execute(text("delete from tf_sql_lab_meta.snapshots where name='shop_v1'"))
            with self.assertRaises(ValueError): provision(c,"shop_v1")
            self.assertEqual(c.scalar(text("select count(*) from shop_v1.products")),26)
            tx.rollback()
    def test_wrong_join_key_nonempty_wrong_result(self):
        correct=self.query("select p.id from shop_v1.order_items i join shop_v1.products p on (i.tenant_id,i.product_id)=(p.tenant_id,p.id) where i.tenant_id=1 and i.order_id=2 order by p.id")
        wrong=self.query("select p.id from shop_v1.order_items i join shop_v1.products p on (i.tenant_id,i.order_id)=(p.tenant_id,p.id) where i.tenant_id=1 and i.order_id=2 order by p.id")
        self.assertEqual(correct,[(2,),(3,)]);self.assertEqual(wrong,[(2,),(2,)])
if __name__=="__main__": unittest.main(verbosity=2)
