"""Pick base papers for a topic: relevance-ranked, full text preferred.

Sources: arXiv (default; no key, every paper has a PDF, preprints only, no
citation counts) or Semantic Scholar (broader coverage and citation counts,
but anonymous requests are heavily rate-limited; set S2_API_KEY).

A candidate pool larger than the requested limit is ranked by BGE-M3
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
import re
import time
import xml.etree.ElementTree as ET
from typing import Callable, Literal

from shared.schemas import Paper

SELECTION_METHOD = "bge_m3_abstract_shortlist_full_text_first_v1"
POOL_MIN, POOL_MAX, POOL_FACTOR, SHORTLIST_FACTOR = 25, 100, 5, 2


def full_text_likely(record: dict) -> bool:
    ids = record.get("externalIds") or {}
    pdf = record.get("openAccessPdf") or {}
    return bool((isinstance(pdf, dict) and pdf.get("url")) or ids.get("ArXiv") or ids.get("PubMedCentral"))


def describe_discovery_error(exc: Exception) -> dict[str, str]:
    """Stage, code and a user-facing message for a failed paper search."""
    import requests
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return {"stage": "discovery", "code": "network_unreachable",
                "message": "Could not reach Semantic Scholar. Check the internet connection and try again."}
    if isinstance(exc, RuntimeError) and "rate-limited" in str(exc):
        return {"stage": "discovery", "code": "rate_limited",
                "message": "Semantic Scholar is rate-limiting requests. Wait a minute and try again, or set a "
                           "free S2_API_KEY in the backend's environment and restart it."}
    if isinstance(exc, requests.HTTPError):
        status = getattr(exc.response, "status_code", None)
        return {"stage": "discovery", "code": f"http_{status}",
                "message": f"Semantic Scholar returned an error (HTTP {status}). Try again later."}
    if isinstance(exc, OSError) and ("local_files_only" in str(exc) or "snapshot" in str(exc).lower()):
        return {"stage": "ranking", "code": "embedding_model_unavailable",
                "message": "The BGE-M3 embedding model is not in the local cache. Start the backend once with "
                           "RGPT_ALLOW_MODEL_DOWNLOAD=1 to download it."}
    return {"stage": "discovery", "code": type(exc).__name__,
            "message": f"Paper search failed ({type(exc).__name__}). See the backend terminal for details."}


Source = Literal["arxiv", "semantic_scholar"]

ARXIV_API = "https://export.arxiv.org/api/query"
ARXIV_USER_AGENT = "researchgpt-v2/0.1 (literature comparison)"
ARXIV_MIN_INTERVAL = 3.0  # arXiv API terms: at most one request every three seconds
_ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
_STOPWORDS = {"a", "an", "and", "the", "of", "in", "on", "for", "to", "with", "by", "from", "at", "or", "as",
              "is", "are", "via", "using", "based", "towards", "toward"}
_last_arxiv_call = 0.0


def _arxiv_terms(query: str) -> list[str]:
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9-]*", query.lower())
    return [w for w in words if w not in _STOPWORDS][:8] or words[:8]


def _arxiv_get(search_query: str, max_results: int, get=None) -> str:
    import requests
    global _last_arxiv_call
    wait = ARXIV_MIN_INTERVAL - (time.monotonic() - _last_arxiv_call)
    if wait > 0:
        time.sleep(wait)
    _last_arxiv_call = time.monotonic()
    resp = (get or requests.get)(ARXIV_API, params={
        "search_query": search_query, "start": 0, "max_results": max_results,
        "sortBy": "relevance", "sortOrder": "descending"},
        headers={"User-Agent": ARXIV_USER_AGENT}, timeout=30)
    resp.raise_for_status()
    return resp.text


def parse_arxiv_feed(xml_text: str) -> list[dict]:
    """Atom entries as Semantic-Scholar-shaped records the finder can rank."""
    records = []
    for entry in ET.fromstring(xml_text).findall("a:entry", _ATOM):
        abs_url = (entry.findtext("a:id", "", _ATOM) or "").strip()
        match = re.search(r"arxiv\.org/abs/(.+?)(v\d+)?$", abs_url)
        if not match:
            continue
        arxiv_id = match.group(1)
        clean = lambda s: re.sub(r"\s+", " ", s or "").strip()
        published = entry.findtext("a:published", "", _ATOM)
        doi = clean(entry.findtext("arxiv:doi", "", _ATOM))
        journal = clean(entry.findtext("arxiv:journal_ref", "", _ATOM))
        category = entry.find("arxiv:primary_category", _ATOM)
        ids = {"ArXiv": arxiv_id}
        if doi:
            ids["DOI"] = doi
        records.append({
            "paperId": "arxiv:" + arxiv_id, "title": clean(entry.findtext("a:title", "", _ATOM)),
            "abstract": clean(entry.findtext("a:summary", "", _ATOM)),
            "year": int(published[:4]) if published[:4].isdigit() else None,
            "venue": journal or ("arXiv " + category.get("term") if category is not None else "arXiv"),
            "authors": [{"name": clean(a.findtext("a:name", "", _ATOM))} for a in entry.findall("a:author", _ATOM)],
            "externalIds": ids, "openAccessPdf": {"url": f"https://arxiv.org/pdf/{arxiv_id}"},
            "source": "arxiv"})
    return records


def fetch_arxiv(query: str, years: tuple[int, int], pool: int, get=None) -> list[dict]:
    """All significant topic words first; if that finds too few, any of them."""
    terms = _arxiv_terms(query)
    dates = f"submittedDate:[{years[0]}01010000 TO {years[1]}12312359]"
    strict = " AND ".join(f"all:{t}" for t in terms)
    records = parse_arxiv_feed(_arxiv_get(f"({strict}) AND {dates}", pool, get))
    if len(records) < pool // 2 and len(terms) > 1:
        loose = " OR ".join(f"all:{t}" for t in terms)
        seen = {r["paperId"] for r in records}
        records += [r for r in parse_arxiv_feed(_arxiv_get(f"({loose}) AND {dates}", pool, get))
                    if r["paperId"] not in seen]
    return records[:pool]


def _fetch_semantic_scholar(query: str, years: tuple[int, int], pool: int) -> list[dict]:
    from src.collection.semantic_scholar import fetch_candidates
    return fetch_candidates(query, years, pool, os.getenv("S2_API_KEY"))


FETCHERS: dict[str, Callable[[str, tuple[int, int], int], list[dict]]] = {
    "arxiv": fetch_arxiv, "semantic_scholar": _fetch_semantic_scholar}


def _default_encoder():
    from pipeline.retrieval.index import BGEEncoder
    return BGEEncoder(device=os.getenv("RGPT_EMBEDDING_DEVICE", "cpu"),
                      local_only=os.getenv("RGPT_ALLOW_MODEL_DOWNLOAD", "0") != "1")


class BasePaperFinder:
    def __init__(self, fetch: Callable[[str, tuple[int, int], int], list[dict]] | None = None,
                 encoder_factory: Callable[[], object] | None = None):
        self.fetch = fetch  # None: choose by source
        self.encoder_factory = encoder_factory or _default_encoder

    def find(self, query: str, limit: int, years: tuple[int, int], source: Source = "arxiv") -> list[Paper]:
        pool = min(POOL_MAX, max(POOL_MIN, limit * POOL_FACTOR))
        records = (self.fetch or FETCHERS[source])(query, years, pool)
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
                "method": SELECTION_METHOD, "source": source, "rank": rank, "relevance_score": round(score, 4),
                "full_text_likely": full_text_likely(record), "pool_fetched": len(records),
                "pool_with_abstract": len(scoreable), "shortlist": len(shortlist), "query": query,
                "years": list(years)}}))
        return papers
