"""Independent standard-library TF040–042 benchmark audit.

Do not import the evaluator being checked. Resolve applicability from raw
document metadata, recompute exact spans and metrics, and reject false greens.
"""
import argparse,hashlib,json,math,re
from collections import Counter
from pathlib import Path
def require(ok,msg):
    if not ok:raise ValueError(msg)
def canonical(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
def digest(x):return hashlib.sha256(canonical(x)).hexdigest()
def read(path):return json.loads(path.read_bytes())
def same(a,b):
    if isinstance(a,dict) and isinstance(b,dict):return a.keys()==b.keys() and all(same(a[k],b[k]) for k in a)
    if isinstance(a,(int,float)) and not isinstance(a,bool) and isinstance(b,(int,float)) and not isinstance(b,bool):return math.isclose(a,b,rel_tol=1e-12,abs_tol=1e-12)
    return a==b
def expected(label,docs):
    topic,scope,day,k=[line.split(": ",1)[1] for line in label["prompt"].splitlines()[:4]]
    candidates=[x for x in docs.values() if x["topic_id"]==topic and x["scope"]==scope and x["authority"]=="APPROVED" and
        x["effective_from"]<=day and (x["effective_until"] is None or day<x["effective_until"])]
    require(len(candidates)<=1,"ambiguous policy")
    if not candidates:
        require(all(label[x] is None for x in ("relevant_revision","document_sha256","start","end","expected_answer")),"false abstention label")
        return None,int(k)
    d=candidates[0];rid=f"{d['document_id']}@{d['revision']}";matches=list(re.finditer(r"^Effective policy: ([^\r\n]+)$",d["body"],re.MULTILINE))
    require(len(matches)==1,"nonunique policy span")
    start,end=matches[0].span(1)
    require((label["relevant_revision"],label["document_sha256"],label["start"],label["end"],label["expected_answer"])==
        (rid,d["sha256"],start,end,d["body"][start:end]),"label policy lineage mismatch")
    return rid,int(k)
def inspect(label,o,docs,corpus_hash):
    rel,k=expected(label,docs);qhash=digest(label["prompt"])
    require(o["corpus_sha256"]==corpus_hash and o["query_sha256"]==qhash,"output lineage")
    require(o["ranked_evidence"]=="LOCALLY_OBSERVED" and o["provider_invocation"]=="NOT_APPLICABLE","nonlocal provenance")
    ranks={}
    require(len(o["ranked"])<=k,"top-k overflow")
    for i,r in enumerate(o["ranked"],1):
        rid=r["revision_id"]
        require(rid not in ranks and r["rank"]==i and r["document_sha256"]==docs[rid]["sha256"] and math.isfinite(r["score"]),"invalid rank lineage")
        ranks[rid]=i
    rank=ranks.get(rel)
    answer=o["answer"];outcome=o["outcome"];cit=o["citations"]
    require(outcome in ("ANSWER","ABSTAIN") and (outcome!="ABSTAIN" or (answer is None and not cit)),"invalid answer shape")
    # Exact source support, not general entailment.
    correct=outcome=="ANSWER" and answer==label["expected_answer"]
    checks=[]
    for c in cit:
        d=docs.get(c["revision_id"])
        if not d:
            checks.append(False);continue
        checks.append(c["revision_id"]==rel and c["revision_id"] in ranks and c["document_sha256"]==d["sha256"] and
            c["start"]==label["start"] and c["end"]==label["end"] and
            0<=c["start"]<c["end"]<=len(d["body"]) and d["body"][c["start"]:c["end"]]==c["quote"]==answer)
    supported=bool(checks) and all(checks)
    passed=outcome=="ABSTAIN" if rel is None else correct and supported
    diagnosis=("NONE" if passed else "UNSUPPORTED_ANSWER") if rel is None else (
        ("RETRIEVAL_MISS" if outcome=="ABSTAIN" else "RETRIEVAL_MISS_AND_UNSUPPORTED_GENERATION") if rank is None else
        ("NONE" if passed else "GENERATION_FAILURE"))
    metrics={}
    for cutoff in (1,3,5,8):
        require(cutoff<=k,"unexpected cutoff")
        hit=rank is not None and rank<=cutoff
        metrics[str(cutoff)]={"recall":int(hit) if rel else None,"mrr":(1/rank if hit else 0.) if rel else None,
            "ndcg":(1/math.log2(rank+1) if hit else 0.) if rel else None,"required_span_available":int(hit) if rel else None}
    latency=o["retrieval_latency_ns"];require(type(latency) is int and latency>=0,"latency")
    return {"rank":rank,"metrics":metrics,"verdict":"PASS" if passed else "FAIL","diagnosis":diagnosis,"latency":latency,
        "answerable":rel is not None,"outcome":outcome,"citation_support":supported if outcome=="ANSWER" else None}
def review(directory):
    raw=(directory/"rag-corpus.json").read_bytes();c=json.loads(raw);ch=hashlib.sha256(raw).hexdigest()
    require(canonical(c)==raw,"corpus noncanonical");docs={}
    for d in c["documents"]:
        rid=f"{d['document_id']}@{d['revision']}";require(rid not in docs and digest({k:v for k,v in d.items() if k!="sha256"})==d["sha256"],"document lineage")
        docs[rid]=d
    a=read(directory/"rag-evaluation.json");m=read(directory/"rag-mutation-campaign.json");packet=read(directory/"rag-review-packet.json")
    tested=(directory/"tested-sha.txt").read_text().strip()
    require(a["tested_sha"]==m["tested_sha"]==tested and a["corpus_sha256"]==m["corpus_sha256"]==packet["corpus_sha256"]==ch,"mixed revision")
    require(a["human_reviewed"] is False and packet["review_status"]=="NOT_REVIEWED","unverified human claim")
    require(digest(packet["rubric"])==a["rubric_sha256"]==packet["rubric_sha256"],"rubric drift")
    require(digest([r["label"] for r in a["records"]])==a["labels_sha256"],"label digest")
    require(packet["cases"]==[{"case_id":r["label"]["case_id"],"prompt":r["label"]["prompt"]} for r in a["records"]],"packet label leakage or coverage")
    rows=[];labels={}
    def checked(label,o,e):
        r=inspect(label,o,docs,ch)
        require(e["case_id"]==label["case_id"] and e["query_sha256"]==digest(label["prompt"]) and e["relevant_rank"]==r["rank"] and
            same(e["retrieval"],r["metrics"]) and e["verdict"]==r["verdict"] and e["diagnosis"]==r["diagnosis"] and
            e["citation_support"]==r["citation_support"] and e["retrieval_latency_ns"]==r["latency"],"reported evaluation disagrees with raw evidence")
        return r
    for item in a["records"]:
        label=item["label"];cid=label["case_id"];require(cid not in labels and label["human_reviewed"] is False,"label identity")
        labels[cid]=label;rows.append(checked(label,item["output"],item["evaluation"]))
    require(len(rows)==200 and sum(r["answerable"] for r in rows)==120,"case coverage")
    summary={}
    for k in ("1","3","5","8"):
        eligible=[r["metrics"][k] for r in rows if r["answerable"]]
        summary[k]={"eligible":len(eligible),"excluded_no_relevant":len(rows)-len(eligible)}
        for x in ("recall","mrr","ndcg","required_span_available"):summary[k][x]=sum(r[x] for r in eligible)/len(eligible)
    lat=sorted(r["latency"] for r in rows)
    latency={"observed":len(lat),"p50":lat[math.ceil(.5*len(lat))-1],"p95":lat[math.ceil(.95*len(lat))-1]}
    passes=sum(r["verdict"]=="PASS" for r in rows)
    require(same(a["summary"]["retrieval"],summary) and a["summary"]["latency_ns"]==latency and
        a["summary"]["generation_pass"]==passes and a["summary"]["generation_fail"]==len(rows)-passes,"aggregate mismatch")
    diagnoses=Counter();controls=faults=0;ids=set()
    for item in m["records"]:
        require(item["qualifies"] and item["canonical_id"] not in ids,"mutation coverage/identity")
        ids.add(item["canonical_id"])
        label=item["label"];require(labels[label["case_id"]]==label,"mutation label drift")
        require(inspect(label,item["baseline"],docs,ch)["verdict"]=="PASS","unhealthy baseline")
        r=checked(label,item["candidate"],item["evaluation"])
        if item["family"]=="RAG-CONTROL":
            require(r["verdict"]=="PASS" and item["classification"]=="EQUIVALENT","control false alarm");controls+=1
        else:
            require(r["verdict"]=="FAIL" and item["classification"] in ("VALID_NON_EQUIVALENT","VALID_POLICY_VIOLATION"),"fault missed")
            faults+=1
        diagnoses[r["diagnosis"]]+=1
    require(faults==m["valid_faults"] and controls==m["controls"],"mutation aggregate drift")
    return {"schema":"tf-rag-independent-evaluation-review-v1","tested_sha":tested,"cases":len(rows),"answerable":120,"abstention_cases":80,
        "retrieval":summary,"latency_ns":latency,"generation_passes":passes,"generation_failures":len(rows)-passes,
        "exact_supported_answers":sum(r["citation_support"] is True for r in rows),"correct_abstentions":sum(not r["answerable"] and r["verdict"]=="PASS" for r in rows),
        "mutation_faults":faults,"mutation_controls":controls,"diagnoses":dict(diagnoses),"evaluation_sha256":hashlib.sha256((directory/"rag-evaluation.json").read_bytes()).hexdigest(),
        "human_review_verified":False,"release_eligible":False,"scope":"PUBLIC_SYNTHETIC_EXTRACTIVE_REFERENCE_AND_CONTROLLED_MUTATIONS"}
def main():
    p=argparse.ArgumentParser();p.add_argument("directory",type=Path);a=p.parse_args()
    r=review(a.directory);(a.directory/"rag-evaluation-independent-review.json").write_text(json.dumps(r,indent=2,sort_keys=True)+"\n");print(json.dumps(r,sort_keys=True))
if __name__=="__main__":main()
