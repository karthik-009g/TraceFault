"""Recompute TF038/039 artifact lineage from a single RAG CI evidence directory."""
import argparse,hashlib,json,math
from collections import Counter
from pathlib import Path
def require(ok,msg):
    if not ok:raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def canonical(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
def review(d):
    raw=(d/"rag-corpus.json").read_bytes();corpus=json.loads(raw);docs=corpus["documents"];dh=sha(raw)
    require(canonical(corpus)==raw and len(docs)>=100,"canonical corpus required")
    by={};groups={}
    for x in docs:
        require(sha(canonical({k:v for k,v in x.items() if k!="sha256"}))==x["sha256"],"document hash drift")
        rid=f"{x['document_id']}@{x['revision']}";require(rid not in by,"duplicate revision")
        require(x["classification"]=="SYNTHETIC_FICTIONAL" and x["license"]=="CC0-1.0","provenance")
        by[rid]=x;groups.setdefault(x["document_id"],[]).append(x)
    require(len(groups)>=100,"logical document minimum")
    for rows in groups.values():
        rows.sort(key=lambda x:x["revision"])
        require([x["revision"] for x in rows]==list(range(1,len(rows)+1)) and rows[0]["supersedes_sha256"] is None,"revision sequence")
        for a,b in zip(rows,rows[1:]):
            require(b["supersedes_sha256"]==a["sha256"] and a["effective_until"]==b["effective_from"],"predecessor lineage")
    runs=json.loads((d/"reference-runs.json").read_bytes());tested=(d/"tested-sha.txt").read_text().strip()
    require(runs["tested_sha"]==tested and runs["corpus_sha256"]==dh,"run corpus or revision mismatch")
    positions=Counter();seen=set();ranks=0
    for row in runs["records"]:
        q=row["query"];o=row["output"];qid=sha(canonical(q));require(qid not in seen,"duplicate query");seen.add(qid)
        require(o["query_sha256"]==qid and o["corpus_sha256"]==dh,"query lineage")
        require(o["ranked_evidence"]=="LOCALLY_OBSERVED" and o["provider_invocation"]=="NOT_APPLICABLE","false provider attribution")
        topic,scope,day=[line.split(": ",1)[1] for line in q.splitlines()[:3]]
        ranked=o["ranked"];require(ranked==sorted(ranked,key=lambda x:(-x["score"],x["revision_id"])),"rank order")
        rm={}
        for i,r in enumerate(ranked,1):
            rid=r["revision_id"];require(rid not in rm and r["rank"]==i and math.isfinite(r["score"]) and r["document_sha256"]==by[rid]["sha256"],"rank provenance")
            rm[rid]=i;ranks+=1
        require(o["outcome"]=="ANSWER" and len(o["citations"])==1,"reference citation required")
        c=o["citations"][0];x=by[c["revision_id"]]
        require(x["topic_id"]==topic and x["scope"]==scope and x["authority"]=="APPROVED" and x["effective_from"]<=day and
                (not x["effective_until"] or day<x["effective_until"]),"citation applicability")
        require(c["document_sha256"]==x["sha256"] and 0<=c["start"]<c["end"]<=len(x["body"]) and x["body"][c["start"]:c["end"]]==c["quote"]==o["answer"],"citation span")
        positions[rm[c["revision_id"]]]+=1
    require(len(seen)==120,"reference scope mismatch")
    traces=json.loads((d/"rag-replay-traces.json").read_bytes())
    require(traces["source_sha256"]==sha((d/"rag-mutation-campaign.json").read_bytes()),"trace source digest")
    ids=set();span_count=0
    for row in traces["traces"]:
        a,b,c=row["spans"]
        require([x["stage"] for x in (a,b,c)]==["CASE","RETRIEVE","GENERATE"] and a["parent_id"] is None and a["trace_id"] not in ids,"trace root")
        require(all(x["parent_id"]==a["span_id"] and x["trace_id"]==a["trace_id"] and a["start_ns"]<=x["start_ns"]<=x["end_ns"]<=a["end_ns"] for x in (b,c)),"trace ancestry/time")
        require(len({x["span_id"] for x in (a,b,c)})==3,"duplicate spans")
        ids.add(a["trace_id"]);span_count+=3
    require(len(ids)==traces["traced_runs"]==32,"trace coverage")
    return {"schema":"tf-rag-lineage-review-v1","tested_sha":tested,"corpus_sha256":dh,"documents":len(docs),"logical_documents":len(groups),
            "authority_counts":dict(Counter(x["authority"] for x in docs)),"reference_records":len(seen),"ranked_rows":ranks,
            "citation_rank_counts":dict(positions),"trace_roots":len(ids),"spans":span_count,
            "provider_invocation":"NOT_VERIFIED","scope":"PUBLIC_SYNTHETIC_LOCAL_REFERENCE","release_eligible":False}
def main():
    p=argparse.ArgumentParser();p.add_argument("directory",type=Path);a=p.parse_args()
    r=review(a.directory);(a.directory/"rag-lineage-review.json").write_text(json.dumps(r,indent=2,sort_keys=True)+"\n");print(json.dumps(r,sort_keys=True))
if __name__=="__main__":main()
