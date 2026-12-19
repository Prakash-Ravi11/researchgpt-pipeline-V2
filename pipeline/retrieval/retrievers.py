"""Executable five-query baseline and optional identity-preserving hybrid adapters."""
from __future__ import annotations

import re

from shared.schemas import Chunk, RetrievalHit

# Verbatim query vocabulary from original retrieval_aware.py at audited SHA.
TARGET_QUERIES = [
    "problem statement research gap motivation background",
    "method approach study design procedure participants sample",
    "results findings outcomes performance evaluation",
    "dataset survey data collection measures instruments",
    "limitations discussion conclusion implications future work",
]


class FiveQueryRetriever:
    def __init__(self, index, per_query: int = 50):
        self.index, self.per_query = index, per_query

    def retrieve(self, paper_id: str, chunks: list[Chunk]) -> list[Chunk]:
        ids = {c.chunk_id for q in TARGET_QUERIES for c in self.index.search(q, paper_id, self.per_query)}
        # Match executable original: source-order union, fallback to all if empty.
        return sorted([c for c in chunks if c.chunk_id in ids] or list(chunks), key=lambda c: c.chunk_index)


class HybridRetriever:
    """BM25 + vector rank fusion, optional cross-encoder; actual chunk IDs throughout.

    Conceptual boundary follows teammate HybridRetriever. This is a narrow new
    adapter, not a claim to reproduce its prefix-based score normalization.
    """
    def __init__(self, index, top_k: int = 50, reranker=None):
        from rank_bm25 import BM25Okapi
        self.bm25_class = BM25Okapi
        self.index, self.top_k, self.reranker = index, top_k, reranker

    def retrieve(self, paper_id: str, chunks: list[Chunk]) -> list[Chunk]:
        corpus = [c for c in chunks if c.paper_id == paper_id]
        if not corpus:
            return []
        selected, scores = self._fuse(paper_id, corpus, corpus)
        return [c.model_copy(update={"retrieval_score": scores[c.chunk_id], "retrieval_rank": rank,
                                    "retrieval_strategy": "hybrid_rrf_v1", "score_kind": "rrf",
                                    "reranked": self.reranker is not None})
                for rank, c in enumerate(selected, 1)]

    def _fuse(self, paper_id: str, corpus: list[Chunk], eligible: list[Chunk]):
        """RRF of BM25 and dense rankings over ``eligible``; returns (selected, scores).

        Dense search asks for enough hits that ``top_k`` eligible ones survive
        when ineligible chunks are filtered out. With ``eligible == corpus``
        this is exactly the original hybrid_rrf_v1 computation.
        """
        tokenize = lambda s: re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", s.lower())
        known = {c.chunk_id for c in corpus}
        by_id = {c.chunk_id: c for c in eligible}
        if not eligible:
            return [], {}
        bm25 = self.bm25_class([tokenize(c.text) for c in eligible])
        dense_k = self.top_k + (len(corpus) - len(eligible))
        scores = {}
        for query in TARGET_QUERIES:
            sparse_scores = bm25.get_scores(tokenize(query))
            sparse = [eligible[i] for i in sorted(range(len(eligible)), key=lambda i: (-sparse_scores[i], eligible[i].chunk_id))
                      if sparse_scores[i] > 0][:self.top_k]
            dense = self.index.search(query, paper_id, dense_k)
            for c in dense:
                if c.chunk_id not in known or c.paper_id != paper_id:
                    raise ValueError("retriever returned unknown chunk identity")
            dense = [c for c in dense if c.chunk_id in by_id][:self.top_k]
            for ranking in (dense, sparse):
                for rank, c in enumerate(ranking, 1):
                    scores[c.chunk_id] = scores.get(c.chunk_id, 0) + 1 / (60 + rank)
        selected = [by_id[cid] for cid in sorted(scores, key=lambda k: (-scores[k], k))[:self.top_k]]
        if self.reranker and selected:
            values = self.reranker.predict([[" ".join(TARGET_QUERIES), c.text] for c in selected])
            if len(values) != len(selected):
                raise ValueError("reranker score count differs from candidates")
            selected = [c for _, c in sorted(zip(values, selected), key=lambda pair: (-float(pair[0]), pair[1].chunk_id))]
        return selected, scores


# Citation-entry cues, applied only inside a section the parser labelled
# "references", so in-text citations in the body are never matched.
_CITATION_CUES = [re.compile(p, re.M) for p in (
    r"^\s*\[\d{1,3}\]", r"arXiv(?: preprint)?\s*:?\s*(?:abs/)?\d{4}\.\d{4,5}", r"\bProceedings\b", r"\bCoRR\b",
    r"\bAdvances in Neural\b", r"\bpages\s+\d+\s*[\u2013-]\s*\d+", r"\b(?:19|20)\d{2}[a-z]?\.?\s*$",
    r"\b(?:19|20)\d{2}\.\s", r"\bet al\.", r"\b\d+\(\d+\):\s*\d+", r"\bTransactions on\b", r"\bJournal of\b",
    r"\bConference on\b", r"\bdoi\b|https?://")]
# Counted per chunk to catch reference lists the parser files under another
# section (two-column layouts can place entries before the "References"
# heading). On the three comparison papers, bibliography chunks scored 9-20
# and no body chunk scored above 1.
_CITATION_DENSITY = re.compile(r"\b(?:19|20)\d{2}[a-z]?\.(?!\d)|\bIn Proceedings\b|"
                               r"\barXiv(?: preprint)?\s*:?\s*(?:abs/)?\d{4}\.\d{4,5}|\bCoRR\b|^\s*\[\d{1,3}\]", re.M)
CITATION_DENSITY_MIN = 4


def exclusion_reason(chunk: Chunk, min_words: int = 4) -> str | None:
    """Why hybrid_v2 keeps a chunk out of ranking, or None to keep it.

    Table-linked chunks are always kept: numeric rows are short but are the
    evidence. Appendix prose and tables under a "references" label are kept
    unless they look like citation entries. Outside that label, a chunk is a
    bibliography entry only if it is dense with citation cues.
    """
    if getattr(chunk, "table_id", None):
        return None
    if chunk.section == "references" and any(p.search(chunk.text) for p in _CITATION_CUES):
        return "bibliography_entry"
    if len(_CITATION_DENSITY.findall(chunk.text)) >= CITATION_DENSITY_MIN:
        return "bibliography_entry"
    if len(chunk.text.split()) < min_words:
        return "short_fragment"
    return None


class HybridV2Retriever(HybridRetriever):
    """hybrid_rrf_v1 fusion over cleaned candidates, plus table-link expansion.

    Opt-in. Bibliography entries and sub-``min_words`` fragments are excluded
    before BM25 and dense ranking, and every exclusion is traced. Selected
    table parts pull in their linked caption/header/row siblings, placed at the
    seed's score position in source order. Delivery stays in score order so
    late sections such as conclusions can reach a word-capped context.
    """
    def __init__(self, index, top_k: int = 50, reranker=None, min_words: int = 4):
        super().__init__(index, top_k=top_k, reranker=reranker)
        self.min_words = min_words

    def retrieve(self, paper_id: str, chunks: list[Chunk]) -> list[Chunk]:
        corpus = [c for c in chunks if c.paper_id == paper_id]
        self.exclusion_trace, self.expansion_trace = [], []
        if not corpus:
            return []
        eligible = []
        for c in corpus:
            reason = exclusion_reason(c, self.min_words)
            if reason:
                self.exclusion_trace.append({"chunk_id": c.chunk_id, "reason": reason})
            else:
                eligible.append(c)
        selected, scores = self._fuse(paper_id, corpus, eligible)
        tables: dict[str, list[Chunk]] = {}
        for c in corpus:
            if getattr(c, "table_id", None):
                tables.setdefault(c.table_id, []).append(c)
        out, seen = [], set()
        for seed in selected:
            if seed.chunk_id in seen:
                continue
            group = sorted(tables.get(getattr(seed, "table_id", None), []), key=lambda c: c.chunk_index) or [seed]
            for c in group:
                if c.chunk_id in seen:
                    continue
                seen.add(c.chunk_id)
                if c.chunk_id == seed.chunk_id:
                    out.append(c.model_copy(update={"retrieval_score": scores[c.chunk_id],
                        "retrieval_strategy": "hybrid_v2", "score_kind": "rrf",
                        "reranked": self.reranker is not None}))
                else:
                    self.expansion_trace.append({"chunk_id": c.chunk_id, "table_id": c.table_id,
                                                 "strategy": "table_link_expansion_v1", "score": None,
                                                 "seed_chunk_id": seed.chunk_id})
                    out.append(c.model_copy(update={"retrieval_score": None,
                        "retrieval_strategy": "table_link_expansion_v1", "score_kind": "unscored_link",
                        "reranked": False}))
        return [c.model_copy(update={"retrieval_rank": rank}) for rank, c in enumerate(out, 1)]


class TableAwareRetriever(FiveQueryRetriever):
    """Versioned caption/header/row link expansion of the unchanged five queries.

    A table must first be found through ordinary retrieval. Expansion uses only
    parser links and canonical IDs, never answer values or extra query terms.
    """
    def retrieve(self, paper_id: str, chunks: list[Chunk]) -> list[Chunk]:
        baseline = super().retrieve(paper_id, chunks)
        seeds = {getattr(c, "table_id", None) for c in baseline} - {None}
        by_id = {c.chunk_id: c for c in baseline}
        self.expansion_trace = []
        for c in chunks:
            if c.paper_id == paper_id and getattr(c, "table_id", None) in seeds and c.chunk_id not in by_id:
                by_id[c.chunk_id] = c
                self.expansion_trace.append({"chunk_id": c.chunk_id, "table_id": c.table_id,
                                             "strategy": "table_link_expansion_v1", "score": None})
        return sorted(by_id.values(), key=lambda c: c.chunk_index)


def scored_records(chunks: list[Chunk], strategy: str, queries: list[dict], expansion=()) -> list[RetrievalHit]:
    """Export source-preserving retrieval records without mixing score scales.

    Dense union score is the best observed cosine similarity across the five
    queries, not a new ranking. Expanded rows have no fabricated dense score.
    Hybrid score is RRF before optional reranking; rank is final returned order.
    """
    best = {}
    for query in queries:
        for hit in query.get("hits", []):
            if hit["chunk_id"] not in best or hit["score"] > best[hit["chunk_id"]]["score"]:
                best[hit["chunk_id"]] = {**hit, "query": query["query"]}
    expanded = {e["chunk_id"] for e in expansion}
    records = []
    for rank, c in enumerate(chunks, 1):
        observed = best.get(c.chunk_id, {})
        is_expanded = c.chunk_id in expanded
        score = getattr(c, "retrieval_score", observed.get("score"))
        records.append(RetrievalHit(chunk=c, rank=rank, score=None if is_expanded else score,
            score_kind="unscored_link" if is_expanded else getattr(c, "score_kind", "cosine_similarity"),
            strategy="table_link_expansion_v1" if is_expanded else strategy,
            query=observed.get("query") if not is_expanded else None))
    return records
