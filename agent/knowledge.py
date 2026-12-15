"""Reproducible small-corpus retrieval; no network, embeddings or untrusted URLs."""
import hashlib
import json
import math
import re
from pathlib import Path
from urllib.parse import urlsplit
from collections import Counter
from functools import lru_cache

PATH = Path(__file__).with_name("knowledge.json")
HOSTS = {"www.nei.nih.gov", "www.nhs.uk", "www.w3.org", "pubmed.ncbi.nlm.nih.gov"}
LOCAL = {"/about", "/unified-report", "/simulation"}
STOP = set("a an the is are of for to in on my me i can how what does do with and it this have you about".split())
REVIEWED_SHA256 = "b29086d2c1e0c3f4e672c916207fe6d434d1e0386336bb67ad9197ce4b75a101"


def tokens(text):
    return [t for t in re.findall(r"[a-z0-9]+", text.lower().replace("colour", "color")) if t not in STOP]


class Knowledge:
    def __init__(self, path=PATH):
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(raw).hexdigest() != REVIEWED_SHA256:
            raise ValueError("Knowledge differs from reviewed release")
        data = json.loads(raw)
        self.version = data["version"]
        self.digest = hashlib.sha256(raw).hexdigest()
        self.chunks = {}
        for c in data["chunks"]:
            if set(c) != {"id", "title", "url", "tags", "text", "basis"}:
                raise ValueError("Invalid knowledge schema")
            if not all(isinstance(v, str) and 0 < len(v) <= 1200 for v in c.values()):
                raise ValueError("Invalid knowledge field")
            u = urlsplit(c["url"])
            if c["url"] not in LOCAL and not (
                u.scheme == "https" and u.hostname in HOSTS and not u.username and not u.port
            ):
                raise ValueError("Unapproved citation URL")
            if c["id"] in self.chunks or not re.fullmatch(r"[a-z][a-z0-9]*", c["id"]):
                raise ValueError("Invalid knowledge ID")
            self.chunks[c["id"]] = c
        self.index = {k: tokens(c["title"] + " " + c["tags"] + " " + c["text"]) for k, c in self.chunks.items()}
        df = Counter(t for words in self.index.values() for t in set(words))
        n = len(self.index)
        self.weights = {key: {t: math.log(1 + (n - df[t] + .5) / (df[t] + .5)) * tf / (tf + 1.2)
                              for t, tf in Counter(words).items()} for key, words in self.index.items()}

    def search(self, query, limit=3):
        terms = set(tokens(query))
        ranked = []
        for key, weights in self.weights.items():
            score = sum(weights.get(term, 0) for term in terms)
            if score > 0:
                ranked.append((score, key))
        return [self.chunks[key] for _, key in sorted(ranked, key=lambda x: (-x[0], x[1]))[:limit]]

    def card(self, key):
        c = self.chunks[key]
        return {"title": c["title"], "text": c["text"], "sources": [{"title": c["title"], "url": c["url"]}], "kind": "education"}


@lru_cache(maxsize=1)
def load_knowledge():
    """Immutable reviewed release, loaded once per process; restart after updates."""
    return Knowledge()
