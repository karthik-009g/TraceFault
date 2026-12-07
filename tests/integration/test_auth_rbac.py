"""TF010: actual PostgreSQL + signed JWT + ASGI boundary tests."""
import os
import secrets
import time
import unittest
from uuid import uuid4

import jwt
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from tracefault.api.app import create_app
from tracefault.auth.jwt_auth import JWTConfig, AuthenticationError, authenticate
from tracefault.auth.rbac import (
    AuthorizationError, Permission, authorize, credential_reference, principal_for_subject,
)
from tracefault.db.models import tables as t
from tracefault.db.migrate import migrate
from tracefault.db.session import make_engine


class AuthIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        cls.engine = make_engine(cls.url)
        with cls.engine.connect() as conn:
            db, version = conn.execute(text("select current_database(), version()")).one()
            if db != "tracefault_test" or not version.startswith("PostgreSQL"):
                raise RuntimeError("Dedicated real PostgreSQL test database required")
            if conn.scalar(text("select version_num from alembic_version")) != "0001":
                raise RuntimeError("Run TF009 regression first")
            print("auth_postgres_server=" + version, flush=True)
        migrate(cls.url,"0002")
        cls.config = JWTConfig(secrets.token_bytes(32), "tracefault-test", "tracefault-api")
        cls.client = TestClient(create_app(cls.engine, cls.config))

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.engine.dispose()

    def setUp(self):
        # Each test uses isolated IDs; no destructive cleanup of unrelated records.
        self.ids = {}
        with self.engine.begin() as conn:
            self.a, self.b = uuid4(), uuid4()
            self.p, self.q, self.r = uuid4(), uuid4(), uuid4()
            for tenant in (self.a,self.b):
                conn.execute(t["tenants"].insert().values(id=tenant,name=str(tenant)))
            for project, tenant in ((self.p,self.a),(self.q,self.a),(self.r,self.b)):
                conn.execute(t["projects"].insert().values(id=project,name="Synthetic",slug=str(project)))
                conn.execute(t["project_tenants"].insert().values(project_id=project,tenant_id=tenant))
            for role in ("VIEWER","REVIEWER","OPERATOR","ADMIN","TENANT_ONLY","DISABLED","FOREIGN"):
                uid = uuid4()
                self.ids[role] = uid
                tenant = self.b if role == "FOREIGN" else self.a
                conn.execute(t["users"].insert().values(id=uid,subject=str(uid),active=role!="DISABLED"))
                conn.execute(t["tenant_memberships"].insert().values(tenant_id=tenant,user_id=uid,
                             role="ADMIN" if role=="TENANT_ONLY" else "MEMBER"))
                if role != "TENANT_ONLY":
                    conn.execute(t["project_memberships"].insert().values(
                        project_id=self.r if role=="FOREIGN" else self.p,tenant_id=tenant,user_id=uid,
                        role=role if role in {"VIEWER","REVIEWER","OPERATOR","ADMIN"} else "ADMIN"))
            self.cred, self.foreign_cred = uuid4(), uuid4()
            for cid, project in ((self.cred,self.p),(self.foreign_cred,self.r)):
                conn.execute(t["api_credentials_refs"].insert().values(
                    id=cid,project_id=project,provider="example",secret_ref="env://SYNTHETIC_"+cid.hex))

    def token(self, identity_role="ADMIN", **overrides):
        now = int(time.time())
        claims = dict(sub=str(self.ids[identity_role]),iss=self.config.issuer,aud=self.config.audience,
                      iat=now,nbf=now,exp=now+120)
        claims.update(overrides)
        return jwt.encode(claims,self.config.key,algorithm="HS256")

    def get(self, project=None, role="ADMIN", suffix="", token=None):
        return self.client.get(f"/api/v1/projects/{project or self.p}{suffix}",
                               headers={"Authorization":"Bearer "+(token or self.token(role))})

    def test_migration_and_scope_tables(self):
        with self.engine.connect() as conn:
            self.assertEqual(conn.scalar(text("select version_num from alembic_version")),"0002")
            self.assertTrue({"tenants","project_tenants","tenant_memberships","project_memberships"} <= set(inspect(conn).get_table_names()))
            print("auth_metadata_tables_verified=4",flush=True)

    def test_valid_identity_and_project_read(self):
        for role in ("VIEWER","REVIEWER","OPERATOR","ADMIN"):
            response=self.get(role=role)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()["role"],role)
            self.assertEqual(response.json()["tenant_id"],str(self.a))

    def test_missing_and_malformed_bearer(self):
        path=f"/api/v1/projects/{self.p}"
        for headers in ({},{"Authorization":"Basic invalid"},{"Authorization":"Bearer invalid"}):
            response=self.client.get(path,headers=headers)
            self.assertEqual(response.status_code,401)
            self.assertEqual(response.headers["www-authenticate"],"Bearer")

    def test_bad_signature_rejected(self):
        claims=jwt.decode(self.token(),options={"verify_signature":False})
        token=jwt.encode(claims,secrets.token_bytes(32),algorithm="HS256")
        self.assertEqual(self.get(token=token).status_code,401)

    def test_unsigned_and_wrong_algorithm_rejected(self):
        claims=jwt.decode(self.token(),options={"verify_signature":False})
        for token in (jwt.encode(claims,key="",algorithm="none"),
                      jwt.encode(claims,self.config.key,algorithm="HS384")):
            self.assertEqual(self.get(token=token).status_code,401)

    def test_issuer_audience_expiry_and_future_rejected(self):
        now=int(time.time())
        for overrides in ({"iss":"wrong"},{"aud":"wrong"},{"aud":["tracefault-api"]},
                          {"iat":now-100,"nbf":now-100,"exp":now-1},
                          {"iat":now+120,"nbf":now+120,"exp":now+240},
                          {"exp":now+3601},{"exp":str(now+120)}):
            with self.subTest(overrides=overrides):
                self.assertEqual(self.get(token=self.token(**overrides)).status_code,401)

    def test_missing_required_claims(self):
        for claim in ("sub","iss","aud","iat","nbf","exp"):
            claims=jwt.decode(self.token(),options={"verify_signature":False})
            del claims[claim]
            self.assertEqual(self.get(token=jwt.encode(claims,self.config.key,algorithm="HS256")).status_code,401)

    def test_inactive_and_unknown_identity(self):
        self.assertEqual(self.get(role="DISABLED").status_code,401)
        self.assertEqual(self.get(token=self.token(sub=str(uuid4()))).status_code,401)

    def test_cross_tenant_same_tenant_and_unknown_project_denied(self):
        for project in (self.q,self.r,uuid4()):
            self.assertEqual(self.get(project=project).status_code,403)
        self.assertEqual(self.get(role="FOREIGN").status_code,403)
        self.assertEqual(self.get(project=self.r,role="FOREIGN").status_code,200)

    def test_tenant_admin_does_not_bypass_explicit_project_membership(self):
        self.assertEqual(self.get(role="TENANT_ONLY").status_code,403)

    def test_claimed_admin_is_not_authority(self):
        token=self.token("VIEWER",role="ADMIN",project_id=str(self.r),tenant_id=str(self.b))
        self.assertEqual(self.get(token=token).json()["role"],"VIEWER")
        self.assertEqual(self.get(suffix="/credentials",token=token).status_code,403)
        self.assertEqual(self.get(project=self.r,token=token).status_code,403)

    def test_project_role_matrix(self):
        expected={
            "VIEWER":{Permission.READ},
            "REVIEWER":{Permission.READ,Permission.REVIEW},
            "OPERATOR":{Permission.READ,Permission.EXECUTE,Permission.CREDENTIAL_USE},
            "ADMIN":set(Permission),
        }
        with self.engine.connect() as conn:
            for role, permissions in expected.items():
                actor=principal_for_subject(conn,str(self.ids[role]))
                for perm in Permission:
                    if perm in permissions:
                        self.assertEqual(authorize(conn,actor,self.p,perm).role,role)
                    else:
                        with self.assertRaises(AuthorizationError):
                            authorize(conn,actor,self.p,perm)
                self.assertEqual(set(self.get(role=role,suffix="/permissions").json()["permissions"]),{p.value for p in permissions})

    def test_credential_references_scope_and_provider(self):
        with self.engine.connect() as conn:
            for role in ("OPERATOR","ADMIN"):
                actor=principal_for_subject(conn,str(self.ids[role]))
                self.assertEqual(credential_reference(conn,actor,self.p,self.cred,"example"),"env://SYNTHETIC_"+self.cred.hex)
                for pid,cid,provider in ((self.p,self.foreign_cred,"example"),(self.r,self.foreign_cred,"example"),(self.p,self.cred,"wrong")):
                    with self.assertRaises(AuthorizationError):
                        credential_reference(conn,actor,pid,cid,provider)
            for role in ("VIEWER","REVIEWER"):
                with self.assertRaises(AuthorizationError):
                    credential_reference(conn,principal_for_subject(conn,str(self.ids[role])),self.p,self.cred,"example")

    def test_credential_list_never_exposes_reference_or_secret(self):
        for role in ("VIEWER","REVIEWER","OPERATOR"):
            self.assertEqual(self.get(role=role,suffix="/credentials").status_code,403)
        response=self.get(suffix="/credentials")
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json(),[{"id":str(self.cred),"provider":"example"}])
        self.assertNotIn("env://",response.text)

    def test_membership_revocation_applies_to_existing_token(self):
        token=self.token("OPERATOR")
        self.assertEqual(self.get(token=token).status_code,200)
        with self.engine.begin() as conn:
            conn.execute(t["project_memberships"].delete().where(
                t["project_memberships"].c.project_id==self.p,
                t["project_memberships"].c.user_id==self.ids["OPERATOR"]))
        self.assertEqual(self.get(token=token).status_code,403)

    def test_database_rejects_cross_tenant_memberships(self):
        with self.engine.begin() as conn:
            for values in (
                dict(project_id=self.r,tenant_id=self.a,user_id=self.ids["VIEWER"],role="ADMIN"),
                dict(project_id=self.r,tenant_id=self.b,user_id=self.ids["VIEWER"],role="ADMIN"),
                dict(project_id=self.q,tenant_id=self.a,user_id=self.ids["VIEWER"],role="SUPERUSER"),
            ):
                with self.assertRaises(IntegrityError):
                    with conn.begin_nested():
                        conn.execute(t["project_memberships"].insert().values(**values))

    def test_invalid_jwt_configuration(self):
        with self.assertRaises(ValueError): JWTConfig(b"short","issuer","audience")
        with self.assertRaises(ValueError): JWTConfig(secrets.token_bytes(32),"","audience")


class ZAuthMigrationTests(unittest.TestCase):
    def test_downgrade_preserves_original_data_and_reupgrade(self):
        url=os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        engine=make_engine(url)
        try:
            with engine.connect() as conn:
                self.assertEqual(conn.scalar(text("select current_database()")),"tracefault_test")
                count=conn.scalar(text("select count(*) from projects"))
                self.assertGreater(count,0)
            migrate(url,"0001",downgrade=True)
            with engine.connect() as conn:
                self.assertEqual(conn.scalar(text("select count(*) from projects")),count)
                self.assertNotIn("project_memberships",inspect(conn).get_table_names())
            migrate(url,"0002")
            with engine.connect() as conn:
                self.assertEqual(conn.scalar(text("select version_num from alembic_version")),"0002")
                self.assertEqual(conn.scalar(text("select count(*) from projects")),count)
                self.assertEqual(conn.scalar(text("select count(*) from project_memberships")),0)
            print("auth_migration_downgrade_reupgrade_preserves_base=true",flush=True)
        finally:
            engine.dispose()


if __name__=="__main__":
    unittest.main(verbosity=2)
