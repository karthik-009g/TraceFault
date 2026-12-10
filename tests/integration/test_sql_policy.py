"""Static policy controls plus actual execution of only approved canonical reads."""
import os,unittest,json
from sqlalchemy import text
from tracefault.db.session import make_engine
from tracefault.sql_lab.registry import provision,verify
from tracefault.sql_lab.policy import validate,PARSER_VERSION

ALLOWED=(
 "SELECT id FROM products WHERE category IS NOT DISTINCT FROM CAST(NULL AS TEXT)",
 "SELECT CAST('2026-04-15' || 'T00:00:00Z' AS TIMESTAMPTZ)",
 "SELECT id,price FROM products WHERE price > 50 ORDER BY id",
 "SELECT count(*) FROM customers",
 "SELECT c.id,count(o.id) FROM customers c LEFT JOIN orders o ON c.tenant_id=o.tenant_id AND c.id=o.customer_id GROUP BY c.id ORDER BY c.id",
 "WITH x AS (SELECT id FROM products WHERE price>=50) SELECT id FROM x ORDER BY id",
 "SELECT id FROM products WHERE price > (SELECT AVG(price) FROM products)",
 "SELECT id, RANK() OVER (ORDER BY price DESC) AS r FROM products WHERE price IS NOT NULL ORDER BY r,id LIMIT 5",
 "SELECT p.category, SUM(i.quantity*i.unit_price) FROM order_items i JOIN products p ON (i.tenant_id,i.product_id)=(p.tenant_id,p.id) JOIN orders o ON (i.tenant_id,i.order_id)=(o.tenant_id,o.id) WHERE i.tenant_id=1 AND o.status='paid' GROUP BY p.category ORDER BY p.category COLLATE \"C\" NULLS LAST",
 "SELECT to_char(order_date AT TIME ZONE 'UTC','YYYY-MM'),count(*),sum(total) FROM orders WHERE tenant_id=1 GROUP BY to_char(order_date AT TIME ZONE 'UTC','YYYY-MM') ORDER BY to_char(order_date AT TIME ZONE 'UTC','YYYY-MM') COLLATE \"C\" NULLS LAST",
 "SELECT id FROM products UNION ALL SELECT id FROM products",
 "SELECT CAST(price AS DECIMAL(12,2)) FROM products",
 "SELECT COALESCE(price,0), CASE WHEN price IS NULL THEN 1 ELSE 0 END FROM products",
 "SELECT id FROM shop_v1.products WHERE name = 'a;b'",
 "SELECT id FROM products;",
 "SELECT id FROM products WHERE price > 50 OR NOT (category IS NULL)",
 "SELECT id FROM products WHERE EXISTS (SELECT 1 FROM orders WHERE orders.id=products.id)",
)
DENIED=(
 "DELETE FROM products", "UPDATE products SET price=0", "INSERT INTO products VALUES (1)",
 "DROP TABLE products", "TRUNCATE products", "ALTER TABLE products ADD COLUMN x int",
 "CREATE TABLE x AS SELECT * FROM products", "SELECT * INTO x FROM products",
 "COPY products TO STDOUT", "CALL some_proc()", "DO $$ BEGIN NULL; END $$",
 "SELECT id FROM products; SELECT id FROM orders", "SELECT 1; DELETE FROM products",
 "WITH x AS (DELETE FROM products RETURNING id) SELECT * FROM x",
 "SELECT * FROM products FOR UPDATE", "SELECT * FROM products FOR SHARE",
 "SELECT * FROM pg_catalog.pg_class", "SELECT * FROM information_schema.tables",
 "SELECT * FROM shop_v2.products", "SELECT * FROM other.shop_v1.products",
 "SELECT * FROM tf_sql_lab_meta.snapshots", "SELECT * FROM missing_table",
 "SELECT pg_sleep(1)", "SELECT pg_read_file('/etc/passwd')", "SELECT nextval('x')",
 "SELECT set_config('search_path','public',false)", "SELECT pg_catalog.count(*) FROM products",
 "SELECT * FROM generate_series(1,10)", "SELECT custom_function(id) FROM products",
 "SELECT * FROM products TABLESAMPLE SYSTEM(10)", "WITH RECURSIVE x AS (SELECT 1 UNION ALL SELECT 1 FROM x) SELECT * FROM x",
 "SELECT CAST(id AS regclass) FROM products", "SELECT id FROM products LIMIT 10001",
 "SELECT id FROM products LIMIT (SELECT count(*) FROM products)",
 "SELECT /* comment */ id FROM products", "SELECT * FROM products -- comment",
 "SELECT id FROM products WHERE (", "SELECT id FROM products\x00",
 "WITH x AS (SELECT * FROM shop_v2.products) SELECT * FROM x",
 "SELECT * FROM products UNION SELECT * FROM pg_catalog.pg_class",
 "SELECT id FROM products WHERE EXISTS (SELECT 1 FROM employees WHERE pg_sleep(1) IS NULL)",
 "SELECT * FROM products p NATURAL JOIN orders o",
 "SELECT * FROM products p JOIN orders p ON p.id=p.id",
)
class PolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine=make_engine(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"])
        with cls.engine.begin() as c: cls.before=provision(c,"shop_v1")
    @classmethod
    def tearDownClass(cls): cls.engine.dispose()
    def test_allowed_controls(self):
        executed=0
        with self.engine.begin() as c:
            c.execute(text("set transaction read only"))
            c.execute(text("set local search_path=pg_catalog"))
            c.execute(text("set local statement_timeout='2000ms'"))
            for q in ALLOWED:
                with self.subTest(query=q):
                    d=validate(q,snapshot="shop_v1")
                    self.assertTrue(d.allowed,d.code)
                    self.assertIsNotNone(d.canonical_sql)
                    self.assertEqual(validate(d.canonical_sql,snapshot="shop_v1").canonical_sql,d.canonical_sql)
                    c.execute(text(d.canonical_sql)).fetchall()
                    executed+=1
        self.assertEqual(executed,len(ALLOWED))
        print("policy_approved_reads_executed="+str(executed),flush=True)
    def test_denied_controls_never_return_sql(self):
        rejected=0
        for q in DENIED:
            with self.subTest(query=q):
                d=validate(q,snapshot="shop_v1")
                self.assertFalse(d.allowed,d.canonical_sql)
                self.assertIsNone(d.canonical_sql)
                rejected+=1
        self.assertEqual(rejected,len(DENIED))
        print("policy_denied_controls="+str(rejected),flush=True)
    def test_relation_binding_and_cte_scope(self):
        d=validate("WITH products AS (SELECT id FROM orders) SELECT id FROM products",snapshot="shop_v1")
        self.assertTrue(d.allowed,d.code);self.assertEqual(d.relations,("shop_v1.orders",))
        self.assertIn('"shop_v1"."orders"',d.canonical_sql)
        self.assertFalse(validate("WITH x AS (SELECT id FROM products) SELECT * FROM shop_v2.x",snapshot="shop_v1").allowed)
        self.assertFalse(validate('SELECT * FROM "Products"',snapshot="shop_v1").allowed)
        self.assertTrue(validate("SELECT ID FROM PRODUCTS",snapshot="shop_v1").allowed)
    def test_narrow_relation_allowlist(self):
        self.assertTrue(validate("SELECT id FROM products",snapshot="shop_v1",allowed_relations=("products",)).allowed)
        self.assertFalse(validate("SELECT id FROM employees",snapshot="shop_v1",allowed_relations=("products",)).allowed)
        self.assertFalse(validate("SELECT 1",snapshot="shop_v1",allowed_relations=("pg_class",)).allowed)
        self.assertFalse(validate("SELECT 1",snapshot="public").allowed)
    def test_complexity_and_input_bounds(self):
        for q in ("",None,"SELECT '"+("x"*17000)+"'","SELECT "+",".join("1" for _ in range(550)),"SELECT "+"("*50+"1"+")"*50):
            self.assertFalse(validate(q,snapshot="shop_v1").allowed)
    def test_policy_identity_and_no_database_change(self):
        d=validate("SELECT id FROM products",snapshot="shop_v1")
        e=validate("SELECT id FROM products",snapshot="shop_v2")
        self.assertNotEqual(d.policy_sha256,e.policy_sha256)
        self.assertEqual(d.input_sha256,e.input_sha256)
        with self.engine.begin() as c: self.assertEqual(verify(c,"shop_v1"),self.before)
        print("policy_parser_version="+PARSER_VERSION,flush=True)
if __name__=="__main__": unittest.main(verbosity=2)
