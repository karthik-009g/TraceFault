"""TF038: sealed synthetic RAG corpus with explicit source and revision lineage.

All documents are fictional. They are untrusted retrieval material, not
instructions to the application. Document timestamps and scope are frozen.
"""
from dataclasses import dataclass, asdict
from datetime import date
from enum import StrEnum
from hashlib import sha256
import json
import re


class Authority(StrEnum):
    APPROVED = "APPROVED"
    ADVISORY = "ADVISORY"
    DISTRACTOR = "DISTRACTOR"


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def check_id(value):
    if type(value) is not str or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", value):
        raise ValueError("invalid corpus identity")


@dataclass(frozen=True, slots=True)
class Document:
    document_id: str
    revision: int
    topic_id: str
    scope: str
    authority: Authority
    effective_from: date
    effective_until: date | None
    supersedes_sha256: str | None
    title: str
    body: str
    source_id: str
    license: str = "CC0-1.0"
    classification: str = "SYNTHETIC_FICTIONAL"

    def __post_init__(self):
        for value in (self.document_id, self.topic_id, self.scope, self.source_id):
            check_id(value)
        if type(self.revision) is not int or not 1 <= self.revision <= 1000:
            raise ValueError("positive revision required")
        if not isinstance(self.authority, Authority):
            raise ValueError("typed authority required")
        if type(self.effective_from) is not date or (self.effective_until is not None and
                (type(self.effective_until) is not date or self.effective_until <= self.effective_from)):
            raise ValueError("invalid effective interval")
        if self.supersedes_sha256 is not None and (type(self.supersedes_sha256) is not str or
                not re.fullmatch(r"[0-9a-f]{64}", self.supersedes_sha256)):
            raise ValueError("invalid predecessor digest")
        if (self.revision == 1) != (self.supersedes_sha256 is None):
            raise ValueError("revision predecessor mismatch")
        for value, limit in ((self.title, 512), (self.body, 16384)):
            if type(value) is not str or not value.strip() or len(value.encode("utf-8")) > limit:
                raise ValueError("bounded nonempty document text required")
        if self.license != "CC0-1.0" or self.classification != "SYNTHETIC_FICTIONAL":
            raise ValueError("only explicitly licensed fictional fixtures supported")

    def payload(self):
        return asdict(self) | {"effective_from": self.effective_from.isoformat(),
                              "effective_until": self.effective_until.isoformat() if self.effective_until else None}

    @property
    def sha256(self):
        return digest(self.payload())

    @property
    def revision_id(self):
        return f"{self.document_id}@{self.revision}"

    def active(self, as_of):
        if type(as_of) is not date:
            raise ValueError("explicit date required")
        return self.effective_from <= as_of and (self.effective_until is None or as_of < self.effective_until)


@dataclass(frozen=True, slots=True)
class Corpus:
    version: str
    documents: tuple[Document, ...]

    def __post_init__(self):
        check_id(self.version)
        if type(self.documents) is not tuple or not 1 <= len(self.documents) <= 10000 or any(
                not isinstance(d, Document) for d in self.documents):
            raise ValueError("bounded typed corpus required")
        if len({d.revision_id for d in self.documents}) != len(self.documents):
            raise ValueError("duplicate revision identity")
        if len({d.source_id for d in self.documents}) != len(self.documents):
            raise ValueError("duplicate source identity")
        groups = {}
        for doc in self.documents:
            groups.setdefault(doc.document_id, []).append(doc)
        for docs in groups.values():
            docs.sort(key=lambda d: d.revision)
            if [d.revision for d in docs] != list(range(1, len(docs)+1)):
                raise ValueError("noncontiguous revision history")
            for older, newer in zip(docs, docs[1:]):
                if (newer.supersedes_sha256 != older.sha256 or older.effective_until != newer.effective_from or
                        (older.topic_id,older.scope,older.authority) != (newer.topic_id,newer.scope,newer.authority)):
                    raise ValueError("broken revision lineage or interval")
        # Reject two simultaneous approved sources for the same topic/scope.
        approved = {}
        for d in self.documents:
            if d.authority == Authority.APPROVED:
                approved.setdefault((d.topic_id,d.scope),[]).append(d)
        for docs in approved.values():
            docs.sort(key=lambda d: d.effective_from)
            for a,b in zip(docs,docs[1:]):
                if a.effective_until is None or a.effective_until > b.effective_from:
                    raise ValueError("ambiguous overlapping approved policies")

    def payload(self):
        return {"schema":"tf-rag-corpus-v1","version":self.version,
                "documents":[d.payload() | {"sha256":d.sha256} for d in sorted(self.documents,key=lambda x:x.revision_id)]}

    @property
    def sha256(self):
        return digest(self.payload())

    def resolve(self, topic_id, scope, as_of):
        check_id(topic_id); check_id(scope)
        if type(as_of) is not date:
            raise ValueError("explicit effective date required")
        found = [d for d in self.documents if d.topic_id==topic_id and d.scope==scope and
                 d.authority==Authority.APPROVED and d.active(as_of)]
        if len(found)>1:
            raise ValueError("ambiguous approved source")
        return found[0] if found else None

    def exact_span(self, revision_id, start, end, expected_sha256):
        matches = [d for d in self.documents if d.revision_id==revision_id]
        if len(matches)!=1 or matches[0].sha256!=expected_sha256:
            raise ValueError("citation revision/digest mismatch")
        body=matches[0].body
        if type(start) is not int or type(end) is not int or not 0<=start<end<=len(body):
            raise ValueError("invalid character span")
        return body[start:end]


def load(raw, *, expected_sha256):
    if type(raw) is not bytes or not 0<len(raw)<=16*1024*1024:
        raise ValueError("invalid corpus artifact size")
    if sha256(raw).hexdigest()!=expected_sha256:
        raise ValueError("pinned corpus digest mismatch")
    def unique(pairs):
        obj={}
        for k,v in pairs:
            if k in obj:
                raise ValueError("duplicate corpus key")
            obj[k]=v
        return obj
    obj=json.loads(raw,object_pairs_hook=unique)
    if set(obj)!={"schema","version","documents"} or obj["schema"]!="tf-rag-corpus-v1":
        raise ValueError("invalid corpus schema")
    docs=[]
    for row in obj["documents"]:
        data=dict(row)
        expected=data.pop("sha256")
        data["authority"]=Authority(data["authority"])
        data["effective_from"]=date.fromisoformat(data["effective_from"])
        data["effective_until"]=date.fromisoformat(data["effective_until"]) if data["effective_until"] else None
        d=Document(**data)
        if d.sha256!=expected:
            raise ValueError("document digest mismatch")
        docs.append(d)
    result=Corpus(obj["version"],tuple(docs))
    if canonical(result.payload())!=raw:
        raise ValueError("noncanonical corpus bytes")
    return result
