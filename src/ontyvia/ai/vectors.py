"""Embeddings and a local vector index (sqlite-vec) for ontology elements and documents."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Protocol

import sqlite_vec


class Embedder(Protocol):
    name: str
    dimensions: int
    same_concept: float  # similarity above which two concepts are treated as candidates for being the same

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def words(text: str) -> list[str]:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [singular(w) for w in re.findall(r"[a-z0-9]+", text.lower())]


def singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


STOP = set("a an the of to for and or in on is are be by with that this it as at from one more which who can has "
           "have".split())


class HashingEmbedder:
    """Works offline with no model. It captures shared words and spelling, not meaning."""

    name, dimensions, same_concept = "hashing-v1", 384, 0.72

    def embed(self, texts):
        out = []
        for text in texts:
            v = [0.0] * self.dimensions
            for w in words(text):
                if w in STOP:
                    continue
                padded = f"#{w}#"
                features = [(w, 1.0)] + [(padded[i:i + 3], 0.35) for i in range(len(padded) - 2)]
                for feature, weight in features:
                    h = int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest())
                    v[h % self.dimensions] += weight if h >> 63 else -weight
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


class FastEmbedder:
    """A small local neural model (`pip install ontyvia[embeddings]`); downloaded on first use."""

    name, dimensions, same_concept = "bge-small-en-v1.5", 384, 0.86

    def __init__(self):
        from fastembed import TextEmbedding

        self._model = TextEmbedding("BAAI/bge-small-en-v1.5")

    def embed(self, texts):
        return [v.tolist() for v in self._model.embed(texts)]


def embedder_from_env(env=os.environ) -> Embedder:
    """ONTYVIA_EMBEDDER = hashing (default) | fastembed"""
    return FastEmbedder() if env.get("ONTYVIA_EMBEDDER") == "fastembed" else HashingEmbedder()


def similarity(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) / ((math.hypot(*a) * math.hypot(*b)) or 1.0)


class VectorIndex:
    """One collection per kind of content. A collection is rebuilt when its fingerprint changes."""

    def __init__(self, path: str | Path, embedder: Embedder):
        self.embedder, self.lock = embedder, threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.enable_load_extension(True)
        sqlite_vec.load(self.db)
        self.db.enable_load_extension(False)
        self.db.execute("CREATE TABLE IF NOT EXISTS collections (name TEXT PRIMARY KEY, fingerprint TEXT)")

    def sync(self, collection: str, items: list[tuple[str, str, dict]]):
        """items: (key, text, payload)"""
        assert re.fullmatch(r"[a-z]+", collection)
        body = json.dumps([self.embedder.name, items], sort_keys=True, default=str)
        fingerprint = hashlib.sha256(body.encode()).hexdigest()
        with self.lock:
            row = self.db.execute("SELECT fingerprint FROM collections WHERE name=?", (collection,)).fetchone()
            if row and row[0] == fingerprint:
                return
            vectors = self.embedder.embed([text for _, text, _ in items]) if items else []
            self.db.execute("BEGIN")
            try:
                self.db.execute(f"DROP TABLE IF EXISTS {collection}_vec")
                self.db.execute(f"DROP TABLE IF EXISTS {collection}_items")
                self.db.execute(f"CREATE VIRTUAL TABLE {collection}_vec USING vec0("
                                f"embedding float[{self.embedder.dimensions}] distance_metric=cosine)")
                self.db.execute(f"CREATE TABLE {collection}_items "
                                "(id INTEGER PRIMARY KEY, key TEXT, text TEXT, payload TEXT)")
                for i, ((key, text, payload), vector) in enumerate(zip(items, vectors), 1):
                    self.db.execute(f"INSERT INTO {collection}_items VALUES (?,?,?,?)", (i, key, text, json.dumps(payload)))
                    self.db.execute(f"INSERT INTO {collection}_vec (rowid, embedding) VALUES (?,?)",
                                    (i, sqlite_vec.serialize_float32(vector)))
                self.db.execute("INSERT OR REPLACE INTO collections VALUES (?,?)", (collection, fingerprint))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def search(self, collection: str, text: str, k=5) -> list[dict]:
        vector = sqlite_vec.serialize_float32(self.embedder.embed([text])[0])
        with self.lock:
            rows = self.db.execute(
                f"SELECT i.key, i.text, i.payload, v.distance FROM {collection}_vec v JOIN {collection}_items i "
                f"ON i.id = v.rowid WHERE v.embedding MATCH ? AND k = ? ORDER BY v.distance", (vector, k)).fetchall()
        return [{"key": r[0], "text": r[1], **json.loads(r[2]), "score": round(1 - r[3], 3)} for r in rows]
