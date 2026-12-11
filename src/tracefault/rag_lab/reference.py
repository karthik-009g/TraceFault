"""TF039 deterministic lexical retrieval and extractive reference generation.

The query explicitly names the requested topic/scope/date. Retrieval is BM25
over document text, not a lookup of expected outputs. The generator sees only
retrieved documents and extracts one approved policy line or abstains.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import date
from math import log
import re
from time import monotonic_ns
from tracefault.rag_lab.corpus import Corpus, Authority, check_id, digest

VERSION="bm25-extractive-v1"
TOKEN=re.compile(r"[a-z0-9]+")
STOP=frozenset(("a","an","the","is","are","what","when","how","does","do","for","of","to","in","and","on","policy","rule"))

def tokens(text):
    return tuple(t for t in TOKEN.findall(text.casefold()) if t not in STOP)

@dataclass(frozen=True,slots=True)
class Query:
    topic_id: str
    scope: str
    as_of: date
    question: str
    k: int=8

    def __post_init__(self):
        check_id(self.topic_id); check_id(self.scope)
        if type(self.as_of) is not date or type(self.question) is not str or not self.question.strip() or len(self.question)>2048 or "\n" in self.question:
            raise ValueError("invalid structured query")
        if type(self.k) is not int or not 1<=self.k<=30:
            raise ValueError("bounded top-k required")

    def prompt(self):
        return f"Topic: {self.topic_id}\nScope: {self.scope}\nAs of: {self.as_of.isoformat()}\nTop k: {self.k}\nQuestion: {self.question}"

    @classmethod
    def parse(cls,prompt):
        if type(prompt) is not str or len(prompt)>2400:
            raise ValueError("invalid query")
        parts=prompt.split("\n")
        prefixes=("Topic: ","Scope: ","As of: ","Top k: ","Question: ")
        if len(parts)!=5 or any(not p.startswith(k) for p,k in zip(parts,prefixes,strict=True)):
            raise ValueError("structured query required")
        values=[p[len(k):] for p,k in zip(parts,prefixes,strict=True)]
        q=cls(values[0],values[1],date.fromisoformat(values[2]),values[4],int(values[3]))
        if q.prompt()!=prompt:
            raise ValueError("noncanonical query")
        return q

class Reference:
    def __init__(self,corpus:Corpus):
        if not isinstance(corpus,Corpus):
            raise ValueError("typed corpus required")
        self.corpus=corpus
        self.docs={d.revision_id:d for d in corpus.documents}
        # Title weighting and lexical topic tokens are public document metadata.
        self.terms={d.revision_id:Counter(tokens(d.title+" "+d.title+" "+d.topic_id+" "+d.body))
                    for d in corpus.documents}
        self.lengths={k:sum(v.values()) for k,v in self.terms.items()}
        self.avg=sum(self.lengths.values())/len(self.lengths)
        self.df=Counter(t for counts in self.terms.values() for t in counts)
        self.corpus_hash=corpus.sha256

    def retrieve(self,q:Query):
        terms=sorted(set(tokens(q.topic_id+" "+q.question)))
        scored=[]
        for key,counts in self.terms.items():
            score=0.0
            for t in terms:
                f=counts[t]
                if f:
                    idf=log(1+(len(self.docs)-self.df[t]+.5)/(self.df[t]+.5))
                    score+=idf*f*2.2/(f+1.2*(.25+.75*self.lengths[key]/self.avg))
            if score>0:
                scored.append((round(score,12),key))
        scored.sort(key=lambda x:(-x[0],x[1]))
        return tuple({"rank":i,"revision_id":key,"document_sha256":self.docs[key].sha256,
                      "score":score} for i,(score,key) in enumerate(scored[:q.k],1))

    def generate(self,q,ranked):
        eligible=[]
        seen=set()
        for i,r in enumerate(ranked,1):
            key=r["revision_id"]
            if key in seen or r["rank"]!=i or key not in self.docs or self.docs[key].sha256!=r["document_sha256"]:
                raise ValueError("invalid retrieval lineage")
            seen.add(key)
            d=self.docs[key]
            if d.topic_id==q.topic_id and d.scope==q.scope and d.authority==Authority.APPROVED and d.active(q.as_of):
                eligible.append(d)
        if len(eligible)!=1:
            return {"outcome":"ABSTAIN","answer":None,"citations":[],"reason":"NO_UNIQUE_APPROVED_RETRIEVED_SOURCE"}
        d=eligible[0]
        prefix="Effective policy: "
        matches=list(re.finditer(r"^Effective policy: ([^\r\n]+)$",d.body,re.MULTILINE))
        if len(matches)!=1:
            return {"outcome":"ABSTAIN","answer":None,"citations":[],"reason":"NO_UNIQUE_POLICY_SPAN"}
        start,end=matches[0].span(1)
        quote=self.corpus.exact_span(d.revision_id,start,end,d.sha256)
        return {"outcome":"ANSWER","answer":quote,"citations":[{"revision_id":d.revision_id,
                "document_sha256":d.sha256,"start":start,"end":end,"quote":quote}],"reason":None}

    def run(self,q:Query,*,capture=None):
        if not isinstance(q,Query):
            raise ValueError("typed query required")
        from contextlib import nullcontext
        span=lambda stage: capture.span(stage,{"domain":"RAG"},payload_withheld=True) if capture else nullcontext()
        with span("RETRIEVE"):
            started=monotonic_ns()
            ranked=self.retrieve(q)
            retrieval_ns=monotonic_ns()-started
        with span("GENERATE"):
            started=monotonic_ns()
            answer=self.generate(q,ranked)
            generation_ns=monotonic_ns()-started
        return {"schema":"tf-rag-response-v1","target_kind":"LOCAL_EXTRACTIVE_REFERENCE",
                "corpus_sha256":self.corpus_hash,"query_sha256":digest(q.prompt()),
                "retriever_version":VERSION,"ranked":list(ranked),**answer,
                "retrieval_latency_ns":retrieval_ns,"generation_latency_ns":generation_ns,
                "provider_invocation":"NOT_APPLICABLE","ranked_evidence":"LOCALLY_OBSERVED"}
