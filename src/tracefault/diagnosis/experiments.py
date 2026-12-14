"""TF062–063 controlled RAG factorial and reserved-group attribution diagnostic.

Fault assignments are planted by the harness, never passed to attribution
methods. The public reserved groups are not independently hidden. All stage
replays invoke the actual reference generator; no external provider.
"""
from collections import Counter
from dataclasses import replace
from random import Random
from time import monotonic_ns
from tracefault.rag_lab.corpus import digest
from tracefault.rag_lab.reference import Reference
from tracefault.rag_lab.evaluation import assess
from tracefault.rag_lab.ground_truth import cases

RETRIEVAL="RAG_RETRIEVAL"
GENERATION="RAG_GENERATION"
FACTORS=(RETRIEVAL,GENERATION)

def ranks(rows):
    return [dict(r,rank=i) for i,r in enumerate(rows,1)]

def stale_answer(ref,case,ranked):
    key="policy."+case.query.topic_id+"@1"
    if key not in {r["revision_id"] for r in ranked}:
        return {"outcome":"ABSTAIN","answer":None,"citations":[],"reason":"NO_SOURCE"}
    doc=ref.docs[key]
    start=doc.body.index("Effective policy: ")+len("Effective policy: ")
    end=doc.body.index("\n",start)
    quote=ref.corpus.exact_span(key,start,end,doc.sha256)
    return {"outcome":"ANSWER","answer":quote,"citations":[{"revision_id":key,
        "document_sha256":doc.sha256,"start":start,"end":end,"quote":quote}],"reason":None}

def execute(ref,case,*,retrieval_fault,generation_fault,seed=None):
    before=ref.corpus.sha256
    start=monotonic_ns()
    ranked=list(ref.retrieve(case.query))
    # Matched synthetic stochastic perturbation: shuffle irrelevant ordering
    # with the same random seed for each factorial cell. Retain all documents
    # except the explicitly intervened source; no truth label enters generator.
    if seed is not None:
        Random(seed).shuffle(ranked)
    if retrieval_fault:
        approved=ref.corpus.resolve(case.query.topic_id,case.query.scope,case.query.as_of)
        ranked=[r for r in ranked if approved is None or r["revision_id"]!=approved.revision_id]
    ranked=ranks(ranked)
    answer=stale_answer(ref,case,ranked) if generation_fault else ref.generate(case.query,ranked)
    out={"corpus_sha256":before,"query_sha256":digest(case.query.prompt()),"ranked":ranked,
         "ranked_evidence":"LOCALLY_OBSERVED",**answer}
    verdict=assess(ref.corpus,case,out)
    if before!=ref.corpus.sha256:raise ValueError("corpus drift")
    # Trace-stage diagnostic uses observed source applicability, not fault IDs.
    applicable=[r for r in ranked if (d:=ref.docs[r["revision_id"]]).authority.value=="APPROVED"
        and d.topic_id==case.query.topic_id and d.scope==case.query.scope and d.active(case.query.as_of)]
    trace={"ranked_count":len(ranked),"applicable_source_count":len(applicable),
           "answer_outcome":answer["outcome"],"citation_support":verdict["citation_support"],
           "expected_answerable":case.expected_answer is not None}
    return {"output":out,"trace":trace,"verdict":verdict["verdict"],
            "protected_before":before,"protected_after":ref.corpus.sha256,
            "elapsed_ns":monotonic_ns()-start}

def factorial(ref,case,seed):
    cells={}
    for a,b in ((False,False),(True,False),(False,True),(True,True)):
        cells[f"{int(a)}{int(b)}"]=execute(ref,case,retrieval_fault=a,generation_fault=b,seed=seed)
    y={k:int(v["verdict"]=="PASS") for k,v in cells.items()}
    # Difference-in-differences of binary contract success, not a statistical
    # interaction significance claim. Both single failures may mask each other.
    interaction=y["11"]-y["10"]-y["01"]+y["00"]
    return {"seed":seed,"cells":cells,"interaction":interaction,
            "classification":"INTERACTION_OBSERVED" if interaction else "NO_BINARY_INTERACTION",
            "provider_invocation":"NOT_APPLICABLE"}

def output_only(observation):
    if observation["verdict"]=="PASS":return []
    # A deliberately conservative baseline: output alone cannot distinguish a
    # missing document from a generation error for an abstention.
    if observation["output"]["outcome"]=="ANSWER":return [GENERATION]
    return []

def trace_only(observation):
    if observation["verdict"]=="PASS":return []
    t=observation["trace"];result=[]
    if t["expected_answerable"] and t["applicable_source_count"]==0:result.append(RETRIEVAL)
    if (t["answer_outcome"]=="ANSWER" and t["citation_support"] is False) or (
        t["applicable_source_count"] and t["answer_outcome"]=="ABSTAIN"):
        result.append(GENERATION)
    return result

def replay_attribution(observation,*,repair_retrieval,repair_generation,repair_both):
    if observation["verdict"]=="PASS":return []
    if any(r["protected_before"]!=observation["protected_before"] or
           r["protected_after"]!=observation["protected_before"]
           for r in (repair_retrieval,repair_generation,repair_both)):
        return []
    a=repair_retrieval["verdict"]=="PASS";b=repair_generation["verdict"]=="PASS"
    if a and not b:return [RETRIEVAL]
    if b and not a:return [GENERATION]
    if not a and not b and repair_both["verdict"]=="PASS":
        # This supports a joint intervention, not unique individual causality.
        return [RETRIEVAL,GENERATION]
    return []

def summarize(records,method):
    faults=[r for r in records if r["truth"]]
    healthy=[r for r in records if not r["truth"]]
    predictions=[r["predictions"][method] for r in records]
    return {"cases":len(records),"fault_cases":len(faults),"healthy_cases":len(healthy),
        "exact_set_accuracy":sum(set(r["truth"])==set(p) for r,p in zip(records,predictions,strict=True))/len(records),
        "top1_hit":sum(bool(r["predictions"][method]) and r["predictions"][method][0] in r["truth"] for r in faults)/len(faults),
        "top2_recall":sum(len(set(r["truth"])&set(r["predictions"][method][:2]))/len(r["truth"]) for r in faults)/len(faults),
        "false_attributions":sum(len(set(p)-set(r["truth"])) for r,p in zip(records,predictions,strict=True)),
        "fault_abstentions":sum(not r["predictions"][method] for r in faults),
        "healthy_false_alarms":sum(bool(r["predictions"][method]) for r in healthy),
        "elapsed_ns":sum(r["cost_ns"][method] for r in records)}

def benchmark(corpus):
    ref=Reference(corpus)
    current=sorted((c for c in cases(corpus) if c.case_id.endswith(".current")),key=lambda c:c.case_id)
    # Explicit group partition frozen by sorted topic identity; no fitting/tuning
    # is performed against reserved topics, which remain public synthetic data.
    development=current[:30];reserved=current[30:]
    if {c.query.topic_id for c in development}&{c.query.topic_id for c in reserved}:raise ValueError("group overlap")
    records=[]
    for case in reserved:
        for a,b in ((False,False),(True,False),(False,True),(True,True)):
            obs=execute(ref,case,retrieval_fault=a,generation_fault=b)
            truth=[stage for stage,active in zip(FACTORS,(a,b),strict=True) if active]
            # Each repair restores one designated stage, leaving the other
            # stage unchanged. No classifier receives the planted truth labels.
            start=monotonic_ns();p=output_only(obs);output_ns=monotonic_ns()-start
            start=monotonic_ns();t=trace_only(obs);trace_ns=monotonic_ns()-start
            start=monotonic_ns()
            ra=execute(ref,case,retrieval_fault=False,generation_fault=b)
            rb=execute(ref,case,retrieval_fault=a,generation_fault=False)
            rab=execute(ref,case,retrieval_fault=False,generation_fault=False)
            r=replay_attribution(obs,repair_retrieval=ra,repair_generation=rb,repair_both=rab)
            replay_ns=monotonic_ns()-start
            records.append({"case_id":case.case_id,"label":case.payload(),"truth":truth,
                "observed":obs,"repairs":{"retrieval":ra,"generation":rb,"joint":rab},
                "predictions":{"output_only":p,"trace_only":t,"replay":r},
                "cost_ns":{"output_only":output_ns,"trace_only":trace_ns,"replay":replay_ns}})
    return {"schema":"tf-attribution-v1","corpus_sha256":corpus.sha256,
        "development_groups":[c.query.topic_id for c in development],
        "reserved_groups":[c.query.topic_id for c in reserved],"records":records,
        "metrics":{m:summarize(records,m) for m in ("output_only","trace_only","replay")},
        "scope":"PUBLIC_RESERVED_RAG_GROUPS","independent_hidden_verified":False,
        "provider_invocation":"NOT_APPLICABLE","release_eligible":False}
