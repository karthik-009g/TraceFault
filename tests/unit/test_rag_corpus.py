"""TF038: corpus inventory, version/conflict controls, provenance and tampering."""
from dataclasses import replace
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import unittest

from tracefault.rag_lab.corpus import Authority, Corpus, canonical, load
from tracefault.rag_lab.seeds import TOPICS, build


class CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus=build()

    def test_inventory(self):
        c=self.corpus
        self.assertEqual(len(TOPICS),40)
        self.assertEqual(len(c.documents),160)
        self.assertEqual(len({d.document_id for d in c.documents}),120)
        self.assertEqual(len({d.body for d in c.documents}),160)
        self.assertEqual(len({d.topic_id for d in c.documents}),40)
        self.assertEqual(len({d.sha256 for d in c.documents}),160)
        self.assertEqual(sum(d.authority==Authority.ADVISORY for d in c.documents),40)
        self.assertEqual(sum(d.authority==Authority.DISTRACTOR for d in c.documents),40)

    def test_all_version_boundary_and_conflicts(self):
        for topic,title,subject,old,new,conflict,scope,other in TOPICS:
            with self.subTest(topic=topic):
                self.assertIsNone(self.corpus.resolve(topic,"standard",date(2025,12,31)))
                a=self.corpus.resolve(topic,"standard",date(2026,6,30))
                b=self.corpus.resolve(topic,"standard",date(2026,7,1))
                self.assertIn(old,a.body)
                self.assertIn(new,b.body)
                self.assertEqual(b.supersedes_sha256,a.sha256)
                self.assertEqual(self.corpus.resolve(topic,"standard",date(2026,12,11)),b)
                note=next(d for d in self.corpus.documents if d.document_id=="note."+topic)
                self.assertIn(conflict,note.body)
                self.assertTrue(note.active(date(2026,12,11)))
                self.assertNotEqual(note.sha256,b.sha256)
                wrong=next(d for d in self.corpus.documents if d.document_id=="other."+topic)
                self.assertIn(other,wrong.body)
                self.assertNotEqual(wrong.scope,b.scope)
                self.assertIsNone(self.corpus.resolve(topic,scope,date(2026,12,11)))

    def test_provenance_and_exact_citations(self):
        for d in self.corpus.documents:
            self.assertEqual(d.classification,"SYNTHETIC_FICTIONAL")
            self.assertEqual(d.license,"CC0-1.0")
            self.assertTrue(d.source_id.startswith("synthetic."))
            # Exercise every nonempty line, including the final line at EOF.
            start=0
            for line in d.body.splitlines(keepends=True):
                content=line.rstrip("\r\n")
                if content:
                    end=start+len(content)
                    self.assertEqual(self.corpus.exact_span(d.revision_id,start,end,d.sha256),content)
                start+=len(line)
            self.assertEqual(start,len(d.body))
        d=self.corpus.documents[0]
        for args in ((d.revision_id,0,10,"0"*64),(d.revision_id,-1,3,d.sha256),
                     (d.revision_id,0,len(d.body)+1,d.sha256),("unknown",0,1,d.sha256)):
            with self.assertRaises(ValueError):
                self.corpus.exact_span(*args)

    def test_canonical_roundtrip_and_order_independence(self):
        raw=canonical(self.corpus.payload())
        self.assertEqual(sha256(raw).hexdigest(),self.corpus.sha256)
        self.assertEqual(build().sha256,self.corpus.sha256)
        self.assertEqual(Corpus(self.corpus.version,tuple(reversed(self.corpus.documents))).sha256,self.corpus.sha256)
        self.assertEqual(load(raw,expected_sha256=self.corpus.sha256).sha256,self.corpus.sha256)

    def test_tampered_body_rejected_even_with_new_outer_hash(self):
        obj=self.corpus.payload()
        obj["documents"][0]["body"]+=" altered"
        raw=canonical(obj)
        with self.assertRaises(ValueError):
            load(raw,expected_sha256=sha256(raw).hexdigest())

    def test_predecessor_and_duplicate_rejected(self):
        a,b,*rest=self.corpus.documents
        for docs in ((a,a,b,*rest),(a,replace(b,supersedes_sha256="0"*64),*rest),
                     (replace(a,effective_until=date(2026,8,1)),b,*rest),(b,*rest)):
            with self.assertRaises(ValueError):
                Corpus(self.corpus.version,docs)

    def test_overlapping_authoritative_policy_rejected(self):
        a,b,*rest=self.corpus.documents
        extra=replace(b,document_id="policy.extra",source_id="synthetic.extra",
                      revision=1,supersedes_sha256=None)
        with self.assertRaises(ValueError):
            Corpus(self.corpus.version,(*self.corpus.documents,extra))

    def test_invalid_inputs_and_unknown_topic(self):
        d=self.corpus.documents[0]
        for changes in (dict(revision=True),dict(body=""),dict(authority="APPROVED"),
                        dict(classification="REAL"),dict(source_id="https://external.example")):
            with self.assertRaises(ValueError):
                replace(d,**changes)
        self.assertIsNone(self.corpus.resolve("unknown","standard",date(2026,12,11)))
        with self.assertRaises(ValueError):
            self.corpus.resolve("refund-window","standard","2026-12-11")

    def test_export_reproducible_artifact(self):
        raw=canonical(self.corpus.payload())
        output=os.environ.get("TRACEFAULT_RAG_EVIDENCE")
        if output:
            p=Path(output)
            p.mkdir(parents=True,exist_ok=True)
            (p/"rag-corpus.json").write_bytes(raw)
            (p/"rag-corpus.sha256").write_text(self.corpus.sha256+"\n",encoding="ascii")
            (p/"corpus-inventory.json").write_text(json.dumps({
                "tested_sha":os.environ.get("GITHUB_SHA","LOCAL_UNCOMMITTED"),
                "corpus_sha256":self.corpus.sha256,"documents":160,"logical_documents":120,
                "topics":40,"approved_revisions":80,"advisory_conflicts":40,"distractors":40,
                "version_boundary_witnesses":40,"classification":"SYNTHETIC_FICTIONAL",
                "independent_human_review":False
            },indent=2,sort_keys=True)+"\n",encoding="utf-8")


if __name__=="__main__":
    unittest.main(verbosity=2)
