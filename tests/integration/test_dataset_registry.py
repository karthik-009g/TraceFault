"""TF011 real PostgreSQL publication, provenance, review and access tests."""
import os
import unittest
from uuid import uuid4
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from pydantic import ValidationError
from tracefault.db.session import make_engine
from tracefault.db.migrate import migrate
from tracefault.db.models import tables as t
from tracefault.auth.rbac import Principal, AuthorizationError
from tracefault.datasets.contracts import DatasetDraft, AnnotationDraft
from tracefault.datasets.registry import publish, read_version, annotate, canonical_digest

H="a"*64

def draft(**changes):
    value={"version":"v1","domain":"SQL","source":"synthetic","license":"CC0",
        "cases":[{"case_key":"dev","split":"DEVELOPMENT","group_key":"a","prompt":"count orders","expected_semantics":{"count":1},"accepted_outputs":[1],"refusal_conditions":[],"source_refs":["synthetic-schema"]},
                 {"case_key":"hidden","split":"HOLDOUT","group_key":"b","prompt":"sum payments","expected_semantics":{"sum":2},"accepted_outputs":[2],"refusal_conditions":[],"source_refs":["synthetic-schema"]}]}
    value.update(changes)
    return DatasetDraft.model_validate(value)

class DatasetIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url=os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        cls.engine=make_engine(cls.url)
        with cls.engine.connect() as conn:
            db,server=conn.execute(text("select current_database(),version()")).one()
            if db!="tracefault_test" or not server.startswith("PostgreSQL"):
                raise RuntimeError("dedicated PostgreSQL database required")
            if conn.scalar(text("select version_num from alembic_version"))!="0002":
                raise RuntimeError("run TF010 regression first")
            print("dataset_postgres_server="+server,flush=True)
        migrate(cls.url,"0003")

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.p,self.q=uuid4(),uuid4()
        self.actors={}
        with self.engine.begin() as c:
            for project in (self.p,self.q):
                tenant=uuid4()
                c.execute(t["tenants"].insert().values(id=tenant,name=str(tenant)))
                c.execute(t["projects"].insert().values(id=project,name="Synthetic",slug=str(project)))
                c.execute(t["project_tenants"].insert().values(project_id=project,tenant_id=tenant))
                for role in ("ADMIN","REVIEWER","VIEWER","OPERATOR"):
                    uid=uuid4()
                    c.execute(t["users"].insert().values(id=uid,subject=str(uid)))
                    c.execute(t["tenant_memberships"].insert().values(tenant_id=tenant,user_id=uid,role="MEMBER"))
                    c.execute(t["project_memberships"].insert().values(project_id=project,tenant_id=tenant,user_id=uid,role=role))
                    self.actors[(project,role)]=Principal(uid,str(uid))
        self.author=self.actors[(self.p,"ADMIN")]
        self.reviewer=self.actors[(self.p,"REVIEWER")]
        self.viewer=self.actors[(self.p,"VIEWER")]

    def published(self,c):
        return publish(c,self.author,self.p,"commerce",draft(),correlation_id="publish")

    def test_canonical_hash_stable_and_sensitive(self):
        d=draft()
        reordered=draft(cases=list(reversed(d.cases)))
        self.assertEqual(canonical_digest(d),canonical_digest(reordered))
        self.assertNotEqual(canonical_digest(d),canonical_digest(draft(version="v2")))

    def test_split_group_and_prompt_leakage_rejected(self):
        for key,value in (("group_key","a"),("prompt"," COUNT   ORDERS "),("case_key","dev")):
            rows=draft().model_dump(mode="json")["cases"]
            rows[1][key]=value
            with self.assertRaises(ValidationError): draft(cases=rows)

    def test_publication_and_hidden_access(self):
        with self.engine.begin() as c:
            v=self.published(c)
            normal=read_version(c,self.viewer,self.p,v,correlation_id="read")
            full=read_version(c,self.reviewer,self.p,v,include_hidden=True,correlation_id="review")
            self.assertEqual(normal["sha256"],canonical_digest(draft()))
            self.assertEqual(len(normal["cases"]),1)
            self.assertEqual(len(full["cases"]),2)
            with self.assertRaises(AuthorizationError):
                read_version(c,self.viewer,self.p,v,include_hidden=True,correlation_id="denied")
            events=c.execute(select(t["audit_events"].c.action).where(t["audit_events"].c.project_id==self.p)).scalars().all()
            self.assertCountEqual(events,["DATASET_PUBLISHED","DATASET_READ","DATASET_READ"])

    def test_cross_tenant_and_role_denial(self):
        with self.engine.begin() as c:
            v=self.published(c)
            with self.assertRaises(AuthorizationError):
                read_version(c,self.actors[(self.q,"ADMIN")],self.p,v,correlation_id="cross")
            with self.assertRaises(AuthorizationError):
                publish(c,self.viewer,self.p,"other",draft(),correlation_id="denied")
            with self.assertRaises(LookupError):
                read_version(c,self.actors[(self.q,"ADMIN")],self.q,v,correlation_id="foreign")

    def test_sealed_rows_reject_sql_mutation(self):
        with self.engine.begin() as c:
            v=self.published(c)
            cases=t["dataset_cases"]; versions=t["dataset_versions"]; seals=t["dataset_seals"]
            statements=[
                versions.update().where(versions.c.id==v).values(content_sha256="b"*64),
                versions.delete().where(versions.c.id==v),
                cases.update().where(cases.c.dataset_version_id==v).values(split="VALIDATION"),
                cases.delete().where(cases.c.dataset_version_id==v),
                cases.insert().values(id=uuid4(),project_id=self.p,dataset_version_id=v,case_key="extra",split="DEVELOPMENT",definition={}),
                seals.delete().where(seals.c.version_id==v),
            ]
            for statement in statements:
                with self.assertRaises(IntegrityError):
                    with c.begin_nested(): c.execute(statement)
            self.assertEqual(len(read_version(c,self.author,self.p,v,include_hidden=True,correlation_id="read")["cases"]),2)

    def test_new_version_does_not_mutate_old(self):
        with self.engine.begin() as c:
            v=self.published(c)
            other=publish(c,self.author,self.p,"commerce",draft(version="v2"),correlation_id="v2")
            self.assertNotEqual(v,other)
            self.assertNotEqual(read_version(c,self.author,self.p,v,correlation_id="old")["sha256"],
                                read_version(c,self.author,self.p,other,correlation_id="new")["sha256"])
            with self.assertRaises(IntegrityError): self.published(c)

    def test_independent_annotation_and_audit(self):
        with self.engine.begin() as c:
            v=self.published(c)
            case=read_version(c,self.reviewer,self.p,v,include_hidden=True,correlation_id="read")["cases"][1]["id"]
            review=AnnotationDraft(rubric_sha256=H,decision="ACCEPT",rationale="checked fixture",source_refs=["source"],independence_attested=True)
            with self.assertRaises(AuthorizationError):
                annotate(c,self.author,self.p,v,case,review,correlation_id="self")
            with self.assertRaises(AuthorizationError):
                annotate(c,self.viewer,self.p,v,case,review,correlation_id="viewer")
            rid=annotate(c,self.reviewer,self.p,v,case,review,correlation_id="review")
            a=t["human_annotations"]
            row=c.execute(select(a).where(a.c.id==rid)).mappings().one()
            self.assertEqual(row["reviewer_id"],self.reviewer.user_id)
            self.assertEqual(row["rubric_sha256"],H)
            for statement in (a.update().where(a.c.id==rid).values(annotation={}),a.delete().where(a.c.id==rid),
                a.insert().values(id=uuid4(),project_id=self.p,case_id=case,reviewer_id=self.author.user_id,annotation={},rubric_sha256=H)):
                with self.assertRaises(IntegrityError):
                    with c.begin_nested(): c.execute(statement)
            self.assertEqual(c.scalar(select(t["audit_events"].c.action).where(t["audit_events"].c.correlation_id=="review",t["audit_events"].c.project_id==self.p)),"DATASET_ANNOTATED")

    def test_atomic_publication_on_audit_failure(self):
        with self.engine.begin() as c:
            with self.assertRaises(ValueError): publish(c,self.author,self.p,"commerce",draft(),correlation_id="")
            self.assertIsNone(c.scalar(select(t["datasets"].c.id).where(t["datasets"].c.project_id==self.p)))

    def test_unsealed_version_is_not_registry_evidence(self):
        with self.engine.begin() as c:
            d,v=uuid4(),uuid4()
            c.execute(t["datasets"].insert().values(id=d,project_id=self.p,name="legacy",domain="SQL"))
            c.execute(t["dataset_versions"].insert().values(id=v,project_id=self.p,dataset_id=d,version="v0",content_sha256=H,provenance={}))
            with self.assertRaises(LookupError): read_version(c,self.author,self.p,v,correlation_id="read")

    def test_requires_explicit_transaction(self):
        with self.engine.connect() as c:
            with self.assertRaises(ValueError): self.published(c)

class ZDatasetMigration(unittest.TestCase):
    def test_downgrade_reupgrade(self):
        url=os.environ["TRACEFAULT_TEST_DATABASE_URL"]
        e=make_engine(url)
        try:
            with e.connect() as c:
                count=c.scalar(text("select count(*) from dataset_versions"))
                self.assertGreater(count,0)
            migrate(url,"0002",downgrade=True)
            with e.connect() as c:
                self.assertEqual(c.scalar(text("select count(*) from dataset_versions")),count)
                self.assertIsNone(c.scalar(text("select to_regclass('dataset_seals')")))
            migrate(url,"0003")
            with e.connect() as c:
                self.assertEqual(c.scalar(text("select version_num from alembic_version")),"0003")
                self.assertEqual(c.scalar(text("select count(*) from dataset_versions")),count)
            print("dataset_migration_downgrade_reupgrade_preserves_versions=true",flush=True)
        finally: e.dispose()

if __name__=="__main__": unittest.main(verbosity=2)
