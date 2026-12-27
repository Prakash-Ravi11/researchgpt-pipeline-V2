"""Dense search within a paper must not depend on the other papers in the project.

Chroma's HNSW index is approximate. Filtered to one paper, its results changed
as other papers were added, so a paper prepared for Kaggle rebuilt a different
request on import (RemoteRequestChanged). At 256 dimensions and 1,000 chunks
the old search already returned a wrong passage at rank 7. Fixture vectors,
not BGE-M3.
"""
import hashlib

import numpy as np

from pipeline.retrieval.index import ChromaIndex
from shared.schemas import Chunk


class HashEncoder:
    """Deterministic 256-dimensional vectors from a text hash (test double)."""
    signature = "TEST-ONLY-hash-encoder"

    def encode(self, texts):
        out = []
        for t in texts:
            seed = int.from_bytes(hashlib.sha256(t.encode()).digest()[:8], "little")
            out.append(np.random.default_rng(seed).normal(size=256).tolist())
        return out


def chunks(paper, count):
    return [Chunk(paper_id=paper, chunk_id=f"{paper}:{i}#0", block_id=f"{paper}:{i}", source="fixture",
                  representation="pdf", page_or_node="1", char_start=10 * i, char_end=10 * i + 9,
                  text=f"{paper} passage {i}", block_type="paragraph") for i in range(count)]


def exact(index, query, paper, n):
    stored = index.collection.get(where={"paper_id": paper}, include=["embeddings"])
    v = np.asarray(stored["embeddings"], dtype=float)
    q = np.asarray(index.encoder.encode([query])[0], dtype=float)
    sims = v @ q / (np.linalg.norm(v, axis=1) * np.linalg.norm(q))
    return [stored["ids"][i] for i in sorted(range(len(sims)), key=lambda i: (-sims[i], stored["ids"][i]))[:n]]


def test_search_is_exact_and_ignores_other_papers(tmp_path):
    index = ChromaIndex("exact", tmp_path / "db", HashEncoder())
    index.replace_paper("A", chunks("A", 1000))
    queries = [f"question {k}" for k in range(20)]
    before = {q: [c.chunk_id for c in index.search(q, "A", 50)] for q in queries}
    for q in queries:
        assert before[q] == exact(index, q, "A", 50)
    for other in ("B", "C", "D"):
        index.replace_paper(other, chunks(other, 700))
    after = {q: [c.chunk_id for c in index.search(q, "A", 50)] for q in queries}
    assert after == before
    hits = index.query_trace[-1]["hits"]
    assert index.query_trace[-1]["strategy"] == "dense_cosine_exact"
    assert [h["rank"] for h in hits] == list(range(1, 51))
    assert all(a["score"] >= b["score"] for a, b in zip(hits, hits[1:]))
    assert index.search("anything", "missing", 5) == []
