"""TF037 candidate: freeze/reveal and leakage checks for independently supplied cases.

A digest is a commitment, not a secret store, reviewer identity proof, or proof
of semantic independence. The caller must keep hidden cases outside developer
access, retain the commitment independently, and authenticate the reviewer.
"""
from dataclasses import dataclass, asdict
from hashlib import sha256
import json
import re
import unicodedata

from tracefault.core.contracts import DatasetSplit
from tracefault.datasets.contracts import DatasetDraft
from tracefault.datasets.registry import canonical_digest

HIDDEN = {DatasetSplit.HOLDOUT, DatasetSplit.ADVERSARIAL}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def check_hash(value):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("exact SHA-256 required")


def clean(draft):
    if not isinstance(draft, DatasetDraft):
        raise ValueError("typed dataset required")
    return DatasetDraft.model_validate(draft.model_dump(mode="json"))


def leakage_check(public, hidden):
    public, hidden = clean(public), clean(hidden)
    if public.domain != hidden.domain:
        raise ValueError("domain mismatch")
    if any(c.split in HIDDEN for c in public.cases) or any(c.split not in HIDDEN for c in hidden.cases):
        raise ValueError("public/hidden split mismatch")
    # No raw prompts or labels in error output. Exact normalized text and
    # independently provided intent group are distinct leakage signals.
    for key in (lambda c: normalized(c.case_key), lambda c: normalized(c.group_key),
                lambda c: normalized(c.prompt)):
        if {key(c) for c in public.cases} & {key(c) for c in hidden.cases}:
            raise ValueError("cross-boundary identity, group or normalized prompt overlap")
    # A repeated exact nontrivial label plus accepted outputs is a review
    # signal, not a universal leak (legitimate cases can have identical answers).
    def labels(c):
        return digest([c.expected_semantics, list(c.accepted_outputs)])
    shared = {labels(c) for c in public.cases} & {labels(c) for c in hidden.cases}
    # Test cross-split Unicode normalized leakage within the hidden set too.
    seen = {}
    for c in hidden.cases:
        for kind, value in (("group", c.group_key), ("prompt", c.prompt)):
            k = (kind, normalized(value))
            if seen.setdefault(k, c.split) != c.split:
                raise ValueError("hidden split overlap")
    return {"public_count": len(public.cases), "hidden_count": len(hidden.cases),
            "shared_exact_label_signatures": len(shared),
            "semantic_leakage_review": "REQUIRED",
            "independent_hidden_set_verified": False}


@dataclass(frozen=True, slots=True)
class Freeze:
    schema: str
    public_sha256: str
    hidden_commitment_sha256: str
    evaluator_sha256: str
    rubric_sha256: str
    environment_sha256: str
    seed: int
    author_id: str
    reviewer_id: str

    def __post_init__(self):
        if self.schema != "tf-heldout-freeze-v1":
            raise ValueError("unknown freeze schema")
        for value in (self.public_sha256, self.hidden_commitment_sha256,
                      self.evaluator_sha256, self.rubric_sha256, self.environment_sha256):
            check_hash(value)
        if type(self.seed) is not int or not -(2**63) <= self.seed < 2**63:
            raise ValueError("locked integer seed required")
        if any(type(x) is not str or not x.strip() or len(x)>128 for x in (self.author_id,self.reviewer_id)):
            raise ValueError("bounded role identities required")
        if normalized(self.author_id) == normalized(self.reviewer_id):
            raise ValueError("distinct reviewer identity required")

    @property
    def sha256(self):
        return digest(asdict(self))


def commitment(hidden, nonce):
    hidden = clean(hidden)
    if type(nonce) is not bytes or len(nonce) != 32:
        raise ValueError("32-byte secret reviewer nonce required")
    return digest(["tf-hidden-commit-v1", nonce.hex(), canonical_digest(hidden)])


def reveal(freeze, *, expected_freeze_sha256, public, hidden, nonce,
           evaluator_sha256, rubric_sha256, environment_sha256, seed):
    if not isinstance(freeze, Freeze) or freeze.sha256 != expected_freeze_sha256:
        raise ValueError("externally pinned freeze mismatch")
    if (canonical_digest(clean(public)) != freeze.public_sha256 or
            commitment(hidden, nonce) != freeze.hidden_commitment_sha256 or
            (evaluator_sha256,rubric_sha256,environment_sha256,seed) !=
            (freeze.evaluator_sha256,freeze.rubric_sha256,freeze.environment_sha256,freeze.seed)
            or type(seed) is not int):
        raise ValueError("frozen input drift")
    result = leakage_check(public, hidden)
    return result | {"freeze_sha256": freeze.sha256, "hidden_sha256": canonical_digest(hidden),
                     "seed": freeze.seed, "status": "COMMITMENT_AND_EXACT_LEAKAGE_CHECKS_PASSED",
                     "reviewer_independence": "NOT_AUTHENTICATED_BY_THIS_MODULE"}
