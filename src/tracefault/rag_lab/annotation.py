"""TF040: opaque review packets and digest-bound adjudication.

Caller owns custody and reviewer authentication. This module never asserts
human independence or converts synthetic labels into independently reviewed truth.
"""
from dataclasses import dataclass,asdict
import re
from tracefault.rag_lab.corpus import digest
from tracefault.rag_lab.ground_truth import RUBRIC,RUBRIC_SHA256
from tracefault.rag_lab.reference import Query

def require(ok,msg):
    if not ok:raise ValueError(msg)
def identity(s):
    require(type(s) is str and re.fullmatch(r"[a-zA-Z0-9_.:@-]{1,128}",s),"invalid reviewer identity")
    return s.casefold()
def hash_value(s):
    require(type(s) is str and re.fullmatch(r"[0-9a-f]{64}",s),"invalid digest")
@dataclass(frozen=True,slots=True)
class Annotation:
    blind_id:str
    packet_sha256:str
    reviewer_id:str
    decision:str
    revision_id:str|None
    document_sha256:str|None
    start:int|None
    end:int|None
    answer:str|None
    rationale:str
    def __post_init__(self):
        hash_value(self.blind_id);hash_value(self.packet_sha256);identity(self.reviewer_id)
        require(type(self.rationale) is str and 0<len(self.rationale.strip())<=4096,"bounded rationale required")
        require(self.decision in ("ANSWER","ABSTAIN","UNCERTAIN"),"invalid annotation decision")
        if self.decision=="ANSWER":
            hash_value(self.document_sha256)
            require(type(self.revision_id) is str and 0<len(self.revision_id)<=160 and type(self.start) is int and
                    type(self.end) is int and 0<=self.start<self.end<=16384 and
                    type(self.answer) is str and 0<len(self.answer)<=16384,"invalid answer annotation")
        else:
            require(all(v is None for v in (self.revision_id,self.document_sha256,self.start,self.end,self.answer)),"non-answer cannot cite")

def prepare(corpus,cases,*,nonce,author_id,reviewer_ids):
    require(type(nonce) is bytes and len(nonce)==32,"private nonce required")
    require(type(reviewer_ids) is tuple and len(reviewer_ids)==3,"two reviewers and adjudicator")
    author=identity(author_id);reviewers=tuple(identity(x) for x in reviewer_ids)
    require(len(set(reviewers))==3 and author not in reviewers,"reviewer separation")
    require(type(cases) is tuple and 1<=len(cases)<=1000,"bounded cases")
    require(len({c.case_id for c in cases})==len(cases),"duplicate case")
    mapping={digest(["tf-rag-blind-v2",nonce.hex(),c.case_id]):{"case_id":c.case_id,"prompt":c.query.prompt()} for c in cases}
    require(len(mapping)==len(cases),"opaque identity collision")
    packet={"schema":"tf-rag-blind-review-v2","corpus_sha256":corpus.sha256,"rubric":RUBRIC,
            "rubric_sha256":RUBRIC_SHA256,"cases":[{"blind_id":k,"prompt":v["prompt"]} for k,v in sorted(mapping.items())]}
    private={"packet_sha256":digest(packet),"mapping":mapping,"author_id":author,"reviewer_ids":reviewers}
    return packet,private

def label(a):
    return {k:getattr(a,k) for k in ("decision","revision_id","document_sha256","start","end","answer")}

def valid_final(corpus,prompt,a):
    q=Query.parse(prompt)
    d=corpus.resolve(q.topic_id,q.scope,q.as_of)
    if a.decision=="ABSTAIN":
        return d is None
    if a.decision!="ANSWER" or d is None or a.revision_id!=d.revision_id or a.document_sha256!=d.sha256:
        return False
    matches=list(re.finditer(r"^Effective policy: ([^\r\n]+)$",d.body,re.MULTILINE))
    return len(matches)==1 and matches[0].span(1)==(a.start,a.end) and matches[0].group(1)==a.answer

def adjudicate(corpus,packet,private,annotations,*,expected_private_sha256):
    hash_value(expected_private_sha256)
    require(digest(private)==expected_private_sha256 and digest(packet)==private["packet_sha256"],"review input drift")
    require(packet=={"schema":"tf-rag-blind-review-v2","corpus_sha256":corpus.sha256,"rubric":RUBRIC,
        "rubric_sha256":RUBRIC_SHA256,"cases":[{"blind_id":k,"prompt":v["prompt"]} for k,v in sorted(private["mapping"].items())]},"packet scope mismatch")
    require(type(annotations) is tuple and len(annotations)<=3*len(private["mapping"]),"bounded annotations")
    r1,r2,arb=private["reviewer_ids"];by={}
    for a in annotations:
        require(isinstance(a,Annotation) and a.packet_sha256==private["packet_sha256"] and a.blind_id in private["mapping"],"annotation scope mismatch")
        who=identity(a.reviewer_id);require(who in (r1,r2,arb),"unexpected reviewer")
        key=(a.blind_id,who);require(key not in by,"duplicate annotation")
        by[key]=a
    rows=[];agreement=disagreements=uncertain=0
    for k,v in sorted(private["mapping"].items()):
        require((k,r1) in by and (k,r2) in by,"missing annotation")
        a,b=by[k,r1],by[k,r2];same=label(a)==label(b)
        needs=not same or a.decision=="UNCERTAIN" or b.decision=="UNCERTAIN"
        disagreements+=int(not same);uncertain+=int("UNCERTAIN" in (a.decision,b.decision))
        if needs:
            require((k,arb) in by,"missing adjudication");final=by[k,arb]
        else:
            require((k,arb) not in by,"unexpected adjudication");final=a;agreement+=1
        require(valid_final(corpus,v["prompt"],final),"final label lacks applicable exact policy evidence")
        rows.append({"case_id":v["case_id"],"blind_id":k,"label":label(final),"review_sha256":digest([asdict(by[k,x]) for x in (r1,r2,arb) if (k,x) in by])})
    return {"schema":"tf-rag-adjudication-v1","packet_sha256":private["packet_sha256"],"private_sha256":expected_private_sha256,
            "records":rows,"raw_annotations_sha256":digest([asdict(a) for a in annotations]),
            "agreement":agreement,"disagreements":disagreements,"uncertain_pairs":uncertain,
            "reviewer_identity_authenticated":False,"independent_human_review_verified":False,"release_eligible":False}
