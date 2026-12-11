"""TF040 public synthetic labels, separate from the SUT and from human review."""
from dataclasses import dataclass, asdict
from datetime import date
from tracefault.rag_lab.corpus import Corpus, digest
from tracefault.rag_lab.reference import Query
from tracefault.rag_lab.seeds import TOPICS

RUBRIC = {
    "version":"tf-rag-review-v1",
    "authority":"Use only approved policy applicable to scope and requested effective date.",
    "answer":"Record exact supporting policy span; abstain if no approved applicable source.",
    "citation":"Record revision identity, document digest and exact character offsets.",
    "review":"Independently inspect documents and prompt without SUT answer or proposed label.",
    "disagreement":"Retain both annotations; adjudicate separately, never overwrite originals."
}
RUBRIC_SHA256=digest(RUBRIC)

@dataclass(frozen=True,slots=True)
class Case:
    case_id:str
    query:Query
    expected_answer:str|None
    relevant_revision:str|None
    document_sha256:str|None
    start:int|None
    end:int|None

    def payload(self):
        return {"case_id":self.case_id,"prompt":self.query.prompt(),"group":self.query.topic_id,
                "expected_answer":self.expected_answer,"relevant_revision":self.relevant_revision,
                "document_sha256":self.document_sha256,"start":self.start,"end":self.end,
                "label_origin":"SYNTHETIC_SEED_SPECIFICATION","human_reviewed":False}

def cases(corpus:Corpus):
    # Derive expected rule/revision from curated seed specification, never
    # from the retriever, generator, rank order, or evaluator under test.
    docs={d.revision_id:d for d in corpus.documents}
    out=[]
    for topic,title,subject,old,new,conflict,scope,other in TOPICS:
        scenarios=(
            ("historical","standard",date(2026,6,30),old,1),
            ("boundary","standard",date(2026,7,1),new,2),
            ("current","standard",date(2026,12,11),new,2),
            ("wrong-scope",scope,date(2026,12,11),None,None),
            ("before-effective","standard",date(2025,12,31),None,None),
        )
        for tag,requested,day,answer,rev in scenarios:
            q=Query(topic,requested,day,f"What is the {title} for {subject}?")
            key=topic+"."+tag
            if rev is None:
                out.append(Case(key,q,None,None,None,None,None))
                continue
            d=docs[f"policy.{topic}@{rev}"]
            if d.body.count(answer)!=1:
                raise ValueError("ambiguous seed witness")
            start=d.body.index(answer)
            end=start+len(answer)
            if (d.topic_id!=topic or d.scope!=requested or d.authority.value!="APPROVED" or
                    not d.active(day) or corpus.exact_span(d.revision_id,start,end,d.sha256)!=answer):
                raise ValueError("seed and corpus witness diverged")
            out.append(Case(key,q,answer,d.revision_id,d.sha256,start,end))
    if len({c.case_id for c in out})!=len(out):
        raise ValueError("duplicate case identity")
    return tuple(out)

def review_packet(corpus,cases_):
    # No expected outputs, rank lists, or evaluator decisions in reviewer packet.
    return {"schema":"tf-rag-blind-review-v1","corpus_sha256":corpus.sha256,
            "rubric":RUBRIC,"rubric_sha256":RUBRIC_SHA256,
            "cases":[{"case_id":c.case_id,"prompt":c.query.prompt()} for c in cases_],
            "review_status":"NOT_REVIEWED"}
