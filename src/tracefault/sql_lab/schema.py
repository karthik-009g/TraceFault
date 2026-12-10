"""Versioned SQL reference-lab migration; independent from platform metadata."""
from hashlib import sha256

REVISION="sql-lab-0001"
TABLES=("tenants","customers","employees","products","orders","order_items","payments","refunds")
DDL=(
"""CREATE TABLE tenants(id integer PRIMARY KEY, name text NOT NULL UNIQUE, timezone text NOT NULL)""",
"""CREATE TABLE customers(tenant_id integer NOT NULL REFERENCES tenants(id), id integer NOT NULL,
 name text NOT NULL, email text, created_at timestamptz NOT NULL, PRIMARY KEY(tenant_id,id))""",
"""CREATE TABLE employees(tenant_id integer NOT NULL REFERENCES tenants(id), id integer NOT NULL,
 name text NOT NULL, department text NOT NULL, salary numeric(12,2) NOT NULL CHECK(salary>=0),
 commission numeric(12,2) CHECK(commission>=0), PRIMARY KEY(tenant_id,id))""",
"""CREATE TABLE products(tenant_id integer NOT NULL REFERENCES tenants(id), id integer NOT NULL,
 name text NOT NULL, price numeric(12,2) CHECK(price>=0), category text, PRIMARY KEY(tenant_id,id))""",
"""CREATE TABLE orders(tenant_id integer NOT NULL REFERENCES tenants(id), id integer NOT NULL,
 customer_id integer NOT NULL, order_date timestamptz NOT NULL, fulfilled_at timestamptz,
 total numeric(12,2) NOT NULL CHECK(total>=0),
 status text NOT NULL CHECK(status IN ('paid','pending','cancelled','refunded')), PRIMARY KEY(tenant_id,id),
 FOREIGN KEY(tenant_id,customer_id) REFERENCES customers(tenant_id,id),
 CHECK(fulfilled_at IS NULL OR fulfilled_at>=order_date))""",
"""CREATE TABLE order_items(tenant_id integer NOT NULL REFERENCES tenants(id), id integer NOT NULL,
 order_id integer NOT NULL, product_id integer NOT NULL, quantity integer NOT NULL CHECK(quantity>0),
 unit_price numeric(12,2) NOT NULL CHECK(unit_price>=0), PRIMARY KEY(tenant_id,id),
 FOREIGN KEY(tenant_id,order_id) REFERENCES orders(tenant_id,id),
 FOREIGN KEY(tenant_id,product_id) REFERENCES products(tenant_id,id))""",
"""CREATE TABLE payments(tenant_id integer NOT NULL REFERENCES tenants(id), id integer NOT NULL,
 order_id integer NOT NULL, amount numeric(12,2) NOT NULL CHECK(amount>=0),
 paid_at timestamptz NOT NULL, status text NOT NULL CHECK(status IN ('settled','failed','pending')),
 PRIMARY KEY(tenant_id,id), FOREIGN KEY(tenant_id,order_id) REFERENCES orders(tenant_id,id))""",
"""CREATE TABLE refunds(tenant_id integer NOT NULL REFERENCES tenants(id), id integer NOT NULL,
 payment_id integer NOT NULL, amount numeric(12,2) NOT NULL CHECK(amount>0),
 refunded_at timestamptz NOT NULL, reason text, PRIMARY KEY(tenant_id,id),
 FOREIGN KEY(tenant_id,payment_id) REFERENCES payments(tenant_id,id))""",
"CREATE INDEX orders_customer_date ON orders(tenant_id,customer_id,order_date)",
"CREATE INDEX items_order ON order_items(tenant_id,order_id)",
"CREATE INDEX items_product ON order_items(tenant_id,product_id)",
"CREATE INDEX payments_order ON payments(tenant_id,order_id)",
"CREATE INDEX refunds_payment ON refunds(tenant_id,payment_id)",
)
MIGRATION_SHA256=sha256("\n".join(DDL).encode()).hexdigest()
