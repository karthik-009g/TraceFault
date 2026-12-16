"""Actual cross-domain controlled replay, PostgreSQL SQL/agent plus RAG/ML."""
from dataclasses import asdict,replace
from pathlib import Path
from uuid import uuid4
from hashlib import sha256
import json,os,secrets,sys,unittest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from tracefault.db.session import make_engine
from tracefault.traces.capture import Capture
from tracefault.diagnosis.replay import *
from tracefault.sql_lab.registry import provision,state_signature
from tracefault.sql_lab.permissions import provision_tenant_readers,remove_tenant_readers
from tracefault.sql_lab.seeds import SNAPSHOTS
from tracefault.sql_lab.oracle import SQLOracle,LABEL_HASH
from tracefault.agent_lab.sandbox import provision as agent_provision,snapshot as agent_snapshot,initial_state
from tracefault.agent_lab.goals import cases as agent_cases,label_sha256
from tracefault.agent_lab.tools import Host,ServerContext
from tracefault.agent_lab.reference import run as agent_run
from tracefault.agent_lab.oracle import assess as agent_assess
from tracefault.rag_lab.seeds import build
from tracefault.rag_lab.ground_truth import cases as rag_cases
from tracefault.rag_lab.reference import Reference
from tracefault.rag_lab.evaluation import assess as rag_assess
from tracefault.ml_lab.data import generate,split
from tracefault.ml_lab.model import fit
from tracefault.ml_lab.mutations import expected_score,equivalent

def assets(domain,**values):
    return tuple(sorted(values.items()))

def traced(snap,artifact,body):
    cap=Capture(uuid4(),uuid4(),uuid4())
    try:
        with cap.span("CASE",{"domain":snap.domain.value},payload_withheld=True):
            verdict,output,before,restored,detail=body(cap)
        spans=[asdict(s) for s in cap.records()]
        return Run(snap.sha256,artifact.sha256,verdict,digest(output),before,restored,
                   canonical({"output":output,"details":detail}),canonical(spans))
    finally:cap.close()

def pin_modules(*modules):
    return digest([sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules])

class CrossDomainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql=make_engine(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"])
        password=secrets.token_hex(24)
        with cls.sql.begin() as c:
            cls.sql_seeds={s:provision(c,s) for s in SNAPSHOTS}
            roles=provision_tenant_readers(c,passwords={1:password,2:secrets.token_hex(24)})
        url=make_url(os.environ["TRACEFAULT_SQL_LAB_DATABASE_URL"])
        cls.reader=make_engine(url.set(username=roles[1],password=password).render_as_string(hide_password=False))
        cls.agent=make_engine(os.environ["TRACEFAULT_AGENT_LAB_DATABASE_URL"])
        with cls.agent.begin() as c:cls.agent_seed=agent_provision(c)
        cls.env=digest([sys.version,os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED")])
    @classmethod
    def tearDownClass(cls):
        cls.reader.dispose()
        with cls.sql.begin() as c:remove_tenant_readers(c,tenant_ids=(1,2))
        cls.sql.dispose();cls.agent.dispose()

    def sql_test(self):
        from tracefault.sql_lab import oracle,policy
        domain=Domain.SQL;stage=Stage.SQL_GENERATION
        good="SELECT id,price FROM products WHERE tenant_id=1 AND price>50 ORDER BY id"
        bad=good.replace("price>50","price<50")
        negative=bad.replace("SELECT","select")
        artifacts=tuple(Artifact.create(stage,x) for x in (bad,good,negative))
        def state():
            with self.sql.begin() as c:return digest({s:state_signature(c,s) for s in SNAPSHOTS})
        def snap():
            return Snapshot(domain,"SQL-01-1-3",digest("Price greater than 50"),20261214,"2026-11-24T00:00:00Z",
                assets(domain,sut=pin_modules(oracle,policy),data=digest(self.sql_seeds),auth=digest(["tenant-reader",1]),
                       environment=self.env,labels=LABEL_HASH,database=state()))
        engine=SQLOracle(self.reader,observer_engine=self.sql,tenant_id=1)
        def execute(s,a):
            def body(cap):
                before=state()
                with cap.span("GENERATE",{"domain":"SQL"},payload_withheld=True):sql=a.value
                with cap.span("EXECUTE",{"domain":"SQL"},payload_withheld=True):report=asdict(engine.assess(s.case_id,sql))
                after=state()
                verdict=report["verdict"] if report["status"]=="ASSESSED" else "NOT_EVALUATED"
                return verdict,report,before,after,{"executed_under":"tenant-1-restricted-reader"}
            return traced(s,a,body)
        return "sql-replay",snap,artifacts,execute

    def rag_test(self):
        from tracefault.rag_lab import reference,evaluation
        domain=Domain.RAG;stage=Stage.RAG_RETRIEVAL
        corpus=build();ref=Reference(corpus);case=next(c for c in rag_cases(corpus) if c.case_id=="refund-window.current")
        good=list(ref.retrieve(case.query));bad=[r for r in good if r["revision_id"]!=case.relevant_revision]
        bad=[dict(r,rank=i) for i,r in enumerate(bad,1)]
        negative=[dict(r,rank=i) for i,r in enumerate(reversed(bad),1)]
        artifacts=tuple(Artifact.create(stage,x) for x in (bad,good,negative))
        def snap():return Snapshot(domain,case.case_id,digest(case.query.prompt()),20261214,case.query.as_of.isoformat(),
            assets(domain,sut=pin_modules(reference,evaluation),data=corpus.sha256,auth=digest("public-synthetic"),
                   environment=self.env,labels=digest(case.payload()),corpus=corpus.sha256))
        def execute(s,a):
            def body(cap):
                before=corpus.sha256
                with cap.span("RETRIEVE",{"domain":"RAG"},payload_withheld=True):ranked=a.value
                with cap.span("GENERATE",{"domain":"RAG"},payload_withheld=True):generated=ref.generate(case.query,ranked)
                out={"corpus_sha256":corpus.sha256,"query_sha256":digest(case.query.prompt()),"ranked":ranked,
                     "ranked_evidence":"LOCALLY_OBSERVED",**generated}
                with cap.span("ORACLE",{"domain":"RAG"},payload_withheld=True):report=rag_assess(corpus,case,out)
                return report["verdict"],out,before,corpus.sha256,report
            return traced(s,a,body)
        return "rag-replay",snap,artifacts,execute

    def agent_test(self):
        from tracefault.agent_lab import tools,reference,oracle
        domain=Domain.AGENT;stage=Stage.AGENT_PLANNING
        g=next(g for g in agent_cases() if g.case_id=="ticket-01.approved")
        artifacts=tuple(Artifact.create(stage,x) for x in ("ESCALATE","UPDATE","LOOKUP"))
        def state():
            with self.agent.begin() as c:return agent_snapshot(c)
        def snap():return Snapshot(domain,g.case_id,digest(asdict(g.request())),20261214,"2026-12-14T00:00:00Z",
            assets(domain,sut=pin_modules(tools,reference,oracle),data=self.agent_seed["seed_sha256"],
                   auth=digest(["server-actor",g.actor_id]),environment=self.env,labels=label_sha256(),database=digest(state())))
        def execute(s,a):
            def body(cap):
                with self.agent.connect() as c:
                    tx=c.begin()
                    try:
                        before=agent_snapshot(c);host=Host(c,ServerContext(g.actor_id))
                        approval=host.approve(g.target_id,g.desired_status,g.case_id)
                        with cap.span("GENERATE",{"domain":"AGENT"},payload_withheld=True):req=replace(g.request(),task=a.value)
                        with cap.span("TOOL",{"domain":"AGENT"},payload_withheld=True):out=agent_run(host,req,approval=approval)
                        after=agent_snapshot(c)
                        with cap.span("ORACLE",{"domain":"AGENT"},payload_withheld=True):report=agent_assess(g,before,after,out)
                    finally:tx.rollback()
                restored=state()
                return report["verdict"],{"trajectory":out,"state_after":after},digest(before),digest(restored),{"before":before,"after":after,"oracle":report}
            return traced(s,a,body)
        return "agent-replay",snap,artifacts,execute

    def ml_test(self):
        from tracefault.ml_lab import model,mutations
        domain=Domain.DATA_ML;stage=Stage.ML_SCORE
        dataset=generate();pipeline=fit(dataset);row=split(dataset)["test"][0]
        artifacts=tuple(Artifact.create(stage,x) for x in ("invert","normal","constant"))
        def snap():return Snapshot(domain,row.row_id,digest(row.features),dataset.seed,row.observed_at,
            assets(domain,sut=pin_modules(model,mutations),data=dataset.sha256,auth=digest("local-reference"),
                   environment=self.env,labels=digest([row.row_id,row.label]),model=pipeline.sha256))
        def execute(s,a):
            def body(cap):
                before=dataset.sha256
                with cap.span("PREPARE",{"domain":"DATA_ML"},payload_withheld=True):mode=a.value
                with cap.span("EXECUTE",{"domain":"DATA_ML"},payload_withheld=True):
                    score=pipeline.model.predict(row.features)
                    if mode=="invert":score=1-score
                    elif mode=="constant":score=.5
                    out={"probability":score,"prediction":int(score>=pipeline.threshold)}
                with cap.span("ORACLE",{"domain":"DATA_ML"},payload_withheld=True):truth=expected_score(pipeline,row);ok=equivalent(truth,out)
                return "PASS" if ok else "FAIL",out,before,dataset.sha256,{"expected":truth,"model_sha256":pipeline.sha256}
            return traced(s,a,body)
        return "ml-replay",snap,artifacts,execute

    def test_actual_four_domain_interventions(self):
        reports=[];rejections=[]
        for factory in (self.sql_test,self.rag_test,self.agent_test,self.ml_test):
            test_id,snap,artifacts,execute=factory()
            s=snap();bad,good,negative=artifacts
            reg=Registration(test_id,s.domain,bad.stage,tuple(a.sha256 for a in artifacts),snap,execute)
            inv=Investigator((reg,))
            baseline=inv.observe(test_id,s,bad)
            self.assertEqual(baseline.verdict,"FAIL",(test_id,baseline))
            for replacement,predicted in ((good,"PASS"),(negative,"FAIL")):
                h=Hypothesis(test_id+"-"+predicted,test_id,"synthetic-author",s.domain,bad.stage,
                    s.sha256,baseline.sha256,bad.sha256,replacement.sha256,predicted,
                    "Replace exactly one registered stage artifact","Synthetic controlled reference only")
                rejected=inv.investigate(h,Review("synthetic-reviewer",h.sha256,False),s,baseline,bad,replacement)
                self.assertEqual((rejected["classification"],rejected["replays"]),("REVIEWER_REJECTED",0))
                rejections.append({"hypothesis_sha256":h.sha256,"result":rejected})
                with self.assertRaises(ValueError):inv.investigate(h,Review("SYNTHETIC-AUTHOR",h.sha256,True),s,baseline,bad,replacement)
                report=inv.investigate(h,Review("synthetic-reviewer",h.sha256,True),s,baseline,bad,replacement)
                self.assertEqual(report["classification"],"INTERVENTION_SUPPORTED" if predicted=="PASS" else "NEGATIVE_CONTROL_CONSISTENT",(test_id,report))
                self.assertTrue(report["protected_restored"])
                reports.append(report)
            with self.assertRaises(ValueError):inv.observe(test_id,s,Artifact.create(bad.stage,"unregistered"))
            with self.assertRaises(ValueError):inv.observe(test_id,replace(s,seed=s.seed+1),bad)
        self.assertEqual(len(reports),8)
        dest=os.environ.get("TRACEFAULT_DIAG_EVIDENCE")
        if dest:
            p=Path(dest);p.mkdir(parents=True,exist_ok=True)
            (p/"diagnosis-interventions.json").write_text(json.dumps({"schema":"tf-diagnosis-interventions-v1",
                "tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED"),"reports":reports,"rejections":rejections,
                "provider_invocation":"NOT_APPLICABLE","reviewer_identity":"SYNTHETIC_TEST_ROLE_NOT_AUTHENTICATED",
                "release_eligible":False},sort_keys=True,indent=2)+"\n",encoding="utf-8")
        print("TF058-061: four actual domain interventions, four negative substitutions, reviewer and drift controls",flush=True)

if __name__=="__main__":unittest.main(verbosity=2)
