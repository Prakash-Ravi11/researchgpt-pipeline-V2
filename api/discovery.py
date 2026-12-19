"""Pick base papers for a topic: relevance-ranked, full text preferred.

A Semantic Scholar pool larger than the requested limit is ranked by BGE-M3
cosine similarity between the topic and each abstract (the approach of the
original collection reranker, with the pinned model revision). The most
relevant 2 x limit form a shortlist; within it, papers whose full text is
likely obtainable (an open-access PDF, arXiv or PubMed Central ID) come first,
so the comparison table can actually be filled without letting an off-topic
open paper displace a relevant one. Every selected paper records how it was
chosen under `selection`.
"""
from __future__ import annotations

import os
from typing import Callable

from shared.schemas import Paper

SELECTION_METHOD = "bge_m3_abstract_shortlist_full_text_first_v1"
POOL_MIN, POOL_MAX, POOL_FACTOR, SHORTLIST_FACTOR = 25, 100, 5, 2


def full_text_likely(record: dict) -> bool:
    ids = record.get("externalIds") or {}
    pdf = record.get("openAccessPdf") or {}
    return bool((isinstance(pdf, dict) and pdf.get("url")) or ids.get("ArXiv") or ids.get("PubMedCentral"))


def _default_fetch(query: str, years: tuple[int, int], pool: int) -> list[dict]:
    from src.collection.semantic_scholar import fetch_candidates
    return fetch_candidates(query, years, pool, os.getenv("S2_API_KEY"))


def _default_encoder():
    from pipeline.retrieval.index import BGEEncoder
    return BGEEncoder(device=os.getenv("RGPT_EMBEDDING_DEVICE", "cpu"),
                      local_only=os.getenv("RGPT_ALLOW_MODEL_DOWNLOAD", "0") != "1")


class BasePaperFinder:
    def __init__(self, fetch: Callable[[str, tuple[int, int], int], list[dict]] | None = None,
                 encoder_factory: Callable[[], object] | None = None):
        self.fetch = fetch or _default_fetch
        self.encoder_factory = encoder_factory or _default_encoder

    def find(self, query: str, limit: int, years: tuple[int, int]) -> list[Paper]:
        pool = min(POOL_MAX, max(POOL_MIN, limit * POOL_FACTOR))
        records = self.fetch(query, years, pool)
        seen, scoreable = set(), []
        for r in records:
            pid = r.get("paperId")
            if pid and pid not in seen and (r.get("abstract") or "").strip():
                seen.add(pid)
                scoreable.append(r)
        if not scoreable:
            return []
        # A dedicated encoder, released afterwards, so ranking never races a
        # running job's shared encoder.
        encoder = self.encoder_factory()
        try:
            vectors = encoder.encode([query] + [r["abstract"] for r in scoreable])
        finally:
            release = getattr(encoder, "release", None)
            if release:
                release()
        q = vectors[0]
        scored = [(r, float(sum(a * b for a, b in zip(q, v)))) for r, v in zip(scoreable, vectors[1:])]
        scored.sort(key=lambda rs: (-rs[1], rs[0]["paperId"]))
        shortlist = scored[:limit * SHORTLIST_FACTOR]
        shortlist.sort(key=lambda rs: (not full_text_likely(rs[0]), -rs[1], rs[0]["paperId"]))
        papers = []
        for rank, (record, score) in enumerate(shortlist[:limit], 1):
            papers.append(Paper.model_validate({**record, "selection": {
                "method": SELECTION_METHOD, "rank": rank, "relevance_score": round(score, 4),
                "full_text_likely": full_text_likely(record), "pool_fetched": len(records),
                "pool_with_abstract": len(scoreable), "shortlist": len(shortlist), "query": query,
                "years": list(years)}}))
        return papers
