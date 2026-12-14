"""TF064 isolated candidate; baseline module is deliberately unmodified.

Candidate reranks a bounded lexical pool by applicability metadata before
truncation. It does not inspect labels or expected outputs.
"""
from dataclasses import replace
from tracefault.rag_lab.reference import Reference

class ApplicableFirst(Reference):
    def retrieve(self,q):
        pool=super().retrieve(replace(q,k=min(30,max(q.k,12))))
        def priority(row):
            d=self.docs[row["revision_id"]]
            return int(not(d.authority.value=="APPROVED" and d.topic_id==q.topic_id
                           and d.scope==q.scope and d.active(q.as_of)))
        ordered=sorted(pool,key=lambda r:(priority(r),r["rank"]))[:q.k]
        return tuple(dict(r,rank=i) for i,r in enumerate(ordered,1))
