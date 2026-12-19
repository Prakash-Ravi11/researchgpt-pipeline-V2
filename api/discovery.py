"""Pick base papers for a topic: relevance-ranked, full text preferred.

Sources:
- auto (default): arXiv first; when arXiv's strict search finds fewer than
  half the pool, or arXiv fails, OpenAlex tops the pool up. Each paper keeps
  the source it came from.
- arxiv: no key, every paper has a PDF, preprints only, no citation counts.
- openalex: journals, conferences, preprints and books in every field, with
  DOIs and citation counts. Keyless use shares a small daily budget per IP;
  set OPENALEX_API_KEY for a personal one.
- semantic_scholar: anonymous requests are heavily rate-limited; set S2_API_KEY.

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
                "message": "Could not reach the paper search service. Check the internet connection and try again."}
    if isinstance(exc, RuntimeError) and "rate-limited" in str(exc):
        return {"stage": "discovery", "code": "rate_limited",
                "message": "Semantic Scholar is rate-limiting requests. Wait a minute and try again, or set a "
                           "free S2_API_KEY in the backend's environment and restart it."}
    if isinstance(exc, requests.HTTPError):
        status = getattr(exc.response, "status_code", None)
        url = str(getattr(exc.response, "url", "") or "")
        service = ("OpenAlex" if "openalex" in url else "arXiv" if "arxiv" in url
                   else "Semantic Scholar" if "semanticscholar" in url else "The paper search service")
        if status == 429:
            hint = (" Its free keyless budget may be used up for today; set OPENALEX_API_KEY in the backend's "
                    "environment, or search arXiv only." if service == "OpenAlex" else " Wait a minute and try again.")
            return {"stage": "discovery", "code": "rate_limited",
                    "message": f"{service} is rate-limiting requests.{hint}"}
        return {"stage": "discovery", "code": f"http_{status}",
                "message": f"{service} returned an error (HTTP {status}). Try again later."}
    if isinstance(exc, OSError) and ("local_files_only" in str(exc) or "snapshot" in str(exc).lower()):
        return {"stage": "ranking", "code": "embedding_model_unavailable",
                "message": "The BGE-M3 embedding model is not in the local cache. Start the backend once with "
                           "RGPT_ALLOW_MODEL_DOWNLOAD=1 to download it."}
    return {"stage": "discovery", "code": type(exc).__name__,
            "message": f"Paper search failed ({type(exc).__name__}). See the backend terminal for details."}


Source = Literal["auto", "arxiv", "openalex", "semantic_scholar"]
USER_AGENT = "researchgpt-v2/0.1 (literature comparison)"

ARXIV_API = "https://export.arxiv.org/api/query"
ARXIV_USER_AGENT = USER_AGENT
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


def fetch_arxiv(query: str, years: tuple[int, int], pool: int, get=None, widen: bool = True) -> list[dict]:
    """All significant topic words first; if that finds too few, any of them."""
    terms = _arxiv_terms(query)
    dates = f"submittedDate:[{years[0]}01010000 TO {years[1]}12312359]"
    strict = " AND ".join(f"all:{t}" for t in terms)
    records = parse_arxiv_feed(_arxiv_get(f"({strict}) AND {dates}", pool, get))
    if widen and len(records) < pool // 2 and len(terms) > 1:
        loose = " OR ".join(f"all:{t}" for t in terms)
        seen = {r["paperId"] for r in records}
        records += [r for r in parse_arxiv_feed(_arxiv_get(f"({loose}) AND {dates}", pool, get))
                    if r["paperId"] not in seen]
    return records[:pool]


OPENALEX_API = "https://api.openalex.org/works"
_OPENALEX_SELECT = ("id,doi,display_name,publication_year,abstract_inverted_index,authorships,"
                    "primary_location,best_oa_location,locations,ids,cited_by_count,type")


def openalex_abstract(inverted: dict | None) -> str:
    """OpenAlex stores abstracts as {word: [positions]}; rebuild the text."""
    if not inverted:
        return ""
    positions = sorted((i, word) for word, idx in inverted.items() for i in idx)
    return " ".join(word for _, word in positions)


def _openalex_arxiv_id(work: dict) -> str | None:
    urls = [(work.get("ids") or {}).get("arxiv") or ""]
    urls += [loc.get("landing_page_url") or "" for loc in work.get("locations") or []]
    for url in urls:
        match = re.search(r"arxiv\.org/abs/(.+?)(v\d+)?$", url)
        if match:
            return match.group(1)
    return None


def parse_openalex_works(works: list[dict]) -> list[dict]:
    """OpenAlex works as Semantic-Scholar-shaped records the finder can rank.

    The paper id is the arXiv id when one exists (so the same paper found via
    arXiv and OpenAlex has one identity), else the DOI, else the OpenAlex id.
    """
    records = []
    for work in works:
        openalex_id = (work.get("id") or "").rsplit("/", 1)[-1]
        if not openalex_id:
            continue
        doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", work.get("doi") or "", flags=re.I).strip()
        arxiv_id = _openalex_arxiv_id(work)
        ids = {"OpenAlex": openalex_id}
        if doi:
            ids["DOI"] = doi
        if arxiv_id:
            ids["ArXiv"] = arxiv_id
        pmcid = re.search(r"(PMC\d+)", (work.get("ids") or {}).get("pmcid") or "")
        if pmcid:
            ids["PubMedCentral"] = pmcid.group(1)
        pdf = (work.get("best_oa_location") or {}).get("pdf_url") or next(
            (loc.get("pdf_url") for loc in work.get("locations") or [] if loc.get("pdf_url")), None)
        venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name")
        paper_id = ("arxiv:" + arxiv_id if arxiv_id else "doi:" + doi.lower() if doi else "openalex:" + openalex_id)
        records.append({
            "paperId": paper_id, "title": re.sub(r"\s+", " ", work.get("display_name") or "").strip(),
            "abstract": openalex_abstract(work.get("abstract_inverted_index")),
            "year": work.get("publication_year"), "venue": venue,
            "authors": [{"name": (a.get("author") or {}).get("display_name") or ""}
                        for a in work.get("authorships") or []],
            "externalIds": ids, "openAccessPdf": {"url": pdf} if pdf else None,
            "citationCount": work.get("cited_by_count"), "publicationType": work.get("type"),
            "source": "openalex"})
    return records


def fetch_openalex(query: str, years: tuple[int, int], pool: int, get=None) -> list[dict]:
    import requests
    params = {"search": query, "per_page": min(pool, 200), "select": _OPENALEX_SELECT,
              "filter": f"from_publication_date:{years[0]}-01-01,to_publication_date:{years[1]}-12-31,"
                        "has_abstract:true"}
    if os.getenv("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    resp = (get or requests.get)(OPENALEX_API, params=params, headers={"User-Agent": USER_AGENT}, timeout=30)
    resp.raise_for_status()
    return parse_openalex_works(resp.json().get("results") or [])[:pool]


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def merge_records(*groups: list[dict]) -> list[dict]:
    """Concatenate, keeping the first copy of a paper seen under any of its
    arXiv id, DOI or normalized title (preprint and published versions)."""
    seen, merged = set(), []
    for group in groups:
        for r in group:
            ids = r.get("externalIds") or {}
            keys = {k for k in (("arxiv", ids.get("ArXiv")), ("doi", (ids.get("DOI") or "").lower()),
                                ("title", _norm_title(r.get("title", "")))) if k[1]}
            keys.add(("id", r.get("paperId")))
            if keys & seen:
                continue
            seen |= keys
            merged.append(r)
    return merged


def fetch_auto(query: str, years: tuple[int, int], pool: int, arxiv=None, openalex=None) -> list[dict]:
    """arXiv first; OpenAlex tops up a thin result or replaces a failed one.

    arXiv's OR-widening is not used here: OpenAlex's relevance search is a
    better source of extra candidates than loosely matching preprints.
    """
    import logging
    arxiv = arxiv or (lambda q, y, n: fetch_arxiv(q, y, n, widen=False))
    openalex = openalex or fetch_openalex
    try:
        records = arxiv(query, years, pool)
    except Exception as exc:  # noqa: BLE001 - fall back on any arXiv failure
        logging.getLogger(__name__).warning("arXiv search failed (%s); using OpenAlex", exc)
        return openalex(query, years, pool)
    if len(records) >= pool // 2:
        return records
    try:
        extra = openalex(query, years, pool)
    except Exception as exc:  # noqa: BLE001 - keep arXiv's results if the top-up fails
        if not records:
            raise
        logging.getLogger(__name__).warning("OpenAlex top-up failed (%s); using arXiv results only", exc)
        return records
    return merge_records(records, extra)[:pool]


def _fetch_semantic_scholar(query: str, years: tuple[int, int], pool: int) -> list[dict]:
    from src.collection.semantic_scholar import fetch_candidates
    return fetch_candidates(query, years, pool, os.getenv("S2_API_KEY"))


FETCHERS: dict[str, Callable[[str, tuple[int, int], int], list[dict]]] = {
    "auto": fetch_auto, "arxiv": fetch_arxiv, "openalex": fetch_openalex,
    "semantic_scholar": _fetch_semantic_scholar}


def _default_encoder():
    from pipeline.retrieval.index import BGEEncoder
    return BGEEncoder(device=os.getenv("RGPT_EMBEDDING_DEVICE", "cpu"),
                      local_only=os.getenv("RGPT_ALLOW_MODEL_DOWNLOAD", "0") != "1")


class BasePaperFinder:
    def __init__(self, fetch: Callable[[str, tuple[int, int], int], list[dict]] | None = None,
                 encoder_factory: Callable[[], object] | None = None):
        self.fetch = fetch  # None: choose by source
        self.encoder_factory = encoder_factory or _default_encoder

    def find(self, query: str, limit: int, years: tuple[int, int], source: Source = "auto") -> list[Paper]:
        pool = min(POOL_MAX, max(POOL_MIN, limit * POOL_FACTOR))
        records = merge_records((self.fetch or FETCHERS[source])(query, years, pool))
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
                "method": SELECTION_METHOD, "source": record.get("source") or source, "search": source, "rank": rank, "relevance_score": round(score, 4),
                "full_text_likely": full_text_likely(record), "pool_fetched": len(records),
                "pool_with_abstract": len(scoreable), "shortlist": len(shortlist), "query": query,
                "years": list(years)}}))
        return papers
