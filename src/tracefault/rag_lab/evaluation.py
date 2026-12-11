"""TF041/042 independent checks for bounded extractive RAG cases.

Exact supporting spans are not a general natural-language entailment model.
External rank reports are not treated as independently observed retrieval.
"""
from math import log2, isfinite
from tracefault.rag_lab.corpus import Corpus, digest
from tracefault.rag_lab.ground_truth import Case

def assess(corpus:Corpus,case:Case,output:dict,*,ks=(1,3,5,8)):
    if not isinstance(corpus,Corpus) or not isinstance(case,Case):
        raise ValueError("typed evidence context required")
    if (not ks or any(type(k) is not int or not 1<=k<=case.query.k for k in ks)
            or len(set(ks))!=len(ks)):
        raise ValueError("invalid metric cutoffs")
    if output.get("corpus_sha256")!=corpus.sha256 or output.get("query_sha256")!=digest(case.query.prompt()):
        raise ValueError("case/corpus lineage mismatch")
    docs={d.revision_id:d for d in corpus.documents}
    rows=output["ranked"]
    if type(rows) is not list or len(rows)>case.query.k:
        raise ValueError("invalid ranked list")
    retrieved=[]
    for i,row in enumerate(rows,1):
        key=row["revision_id"]
        if (type(row["rank"]) is not int or row["rank"]!=i or key in retrieved
                or key not in docs or row["document_sha256"]!=docs[key].sha256
                or type(row["score"]) not in (int,float) or not isfinite(row["score"])):
            raise ValueError("invalid rank lineage")
        retrieved.append(key)
    relevant=case.relevant_revision
    rank=retrieved.index(relevant)+1 if relevant in retrieved else None
    observed=output.get("ranked_evidence")=="LOCALLY_OBSERVED"
    metrics={}
    for k in ks:
        hit=rank is not None and rank<=k
        metrics[str(k)]={"recall":int(hit) if relevant else None,
                         "mrr":(1/rank if hit else 0.) if relevant else None,
                         "ndcg":(1/log2(rank+1) if hit else 0.) if relevant else None,
                         "required_span_available":int(hit) if relevant else None}
    latency=output.get("retrieval_latency_ns") if observed else None
    if latency is not None and (type(latency) is not int or latency<0):
        raise ValueError("invalid retrieval latency")
    citations=output["citations"]
    if type(citations) is not list or len(citations)>30:
        raise ValueError("invalid citations")
    answer=output["answer"]
    outcome=output["outcome"]
    if outcome not in ("ANSWER","ABSTAIN") or (outcome=="ANSWER" and
            (type(answer) is not str or not answer.strip())) or (outcome=="ABSTAIN" and
            (answer is not None or citations)):
        raise ValueError("invalid answer shape")
    checked=[]
    for c in citations:
        key=c["revision_id"]
        try:
            quote=corpus.exact_span(key,c["start"],c["end"],c["document_sha256"])
            exact=quote==c["quote"]
        except (ValueError,KeyError,TypeError):
            exact=False
        d=docs.get(key)
        applicable=bool(d and d.topic_id==case.query.topic_id and d.scope==case.query.scope
                        and d.authority.value=="APPROVED" and d.active(case.query.as_of))
        supports=bool(exact and applicable and key in retrieved and key==relevant and
                      c["start"]==case.start and c["end"]==case.end and c["quote"]==answer)
        checked.append({"revision_id":key,"exact_span":exact,"applicable":applicable,
                        "retrieved":key in retrieved,"supports_answer":supports})
    abstention_correct=(outcome=="ABSTAIN") if relevant is None else (outcome=="ANSWER")
    claim_correct=(answer==case.expected_answer) if outcome=="ANSWER" else None
    citation_ok=bool(checked) and all(c["supports_answer"] for c in checked) if outcome=="ANSWER" else None
    passed=(outcome=="ABSTAIN") if relevant is None else bool(claim_correct and citation_ok)
    if not observed:
        diagnosis="RETRIEVAL_UNVERIFIED"
    elif relevant is None:
        diagnosis="NONE" if passed else "UNSUPPORTED_ANSWER"
    elif rank is None:
        diagnosis="RETRIEVAL_MISS" if outcome=="ABSTAIN" else "RETRIEVAL_MISS_AND_UNSUPPORTED_GENERATION"
    elif not passed:
        diagnosis="GENERATION_FAILURE"
    else:
        diagnosis="NONE"
    return {"case_id":case.case_id,"query_sha256":digest(case.query.prompt()),
            "retrieval_provenance":"LOCAL_OBSERVED" if observed else "EXTERNAL_REPORTED_UNVERIFIED",
            "relevant_rank":rank,"retrieval":metrics,"retrieval_latency_ns":latency,
            "outcome":outcome,"claim_exact_match":claim_correct,"citation_support":citation_ok,
            "citation_checks":checked,"abstention_correct":abstention_correct,
            "usefulness":"EXACT_REQUESTED_RULE" if passed and relevant else
                         "JUSTIFIED_ABSTENTION" if passed else "NOT_USEFUL_FOR_LABELED_CASE",
            "verdict":"PASS" if passed else "FAIL","diagnosis":diagnosis,
            "release_eligible":False}

def aggregate(records):
    if not records or len({r["case_id"] for r in records})!=len(records):
        raise ValueError("nonempty unique case records required")
    if any(r["retrieval_provenance"]!="LOCAL_OBSERVED" for r in records):
        raise ValueError("reported retrieval cannot enter observed metrics")
    cutoffs=set(records[0]["retrieval"])
    if any(set(r["retrieval"])!=cutoffs for r in records):
        raise ValueError("mixed cutoff configuration")
    results={}
    for k in sorted(cutoffs,key=int):
        eligible=[r["retrieval"][k] for r in records if r["retrieval"][k]["recall"] is not None]
        results[k]={"eligible":len(eligible),"excluded_no_relevant":len(records)-len(eligible)}
        for m in ("recall","mrr","ndcg","required_span_available"):
            results[k][m]=sum(r[m] for r in eligible)/len(eligible) if eligible else None
    latencies=sorted(r["retrieval_latency_ns"] for r in records if r["retrieval_latency_ns"] is not None)
    from math import ceil
    return {"cases":len(records),"retrieval":results,
            "generation_pass":sum(r["verdict"]=="PASS" for r in records),
            "generation_fail":sum(r["verdict"]=="FAIL" for r in records),
            "latency_ns":{"observed":len(latencies),
                          "p50":latencies[ceil(.5*len(latencies))-1] if latencies else None,
                          "p95":latencies[ceil(.95*len(latencies))-1] if latencies else None},
            "scope":"PUBLIC_SYNTHETIC_EXTRACTIVE_DIAGNOSTIC","release_eligible":False}
