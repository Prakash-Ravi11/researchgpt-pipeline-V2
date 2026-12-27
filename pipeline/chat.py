"""Ask a question about a project's papers; every quote in the answer is checked.

The question is answered only from labelled passages (P1, P2, ...) of the
project's finished papers. The model returns JSON (Ollama structured output):
a list of points, each with the passage number, a quote copied from it and a
one-sentence answer. Free-text answers from Qwen 2.5 7B left out or mangled
the quotation marks (0 of 8 quotes checkable in a live test); with the JSON
schema 5 of 9 were found word for word. When the answer is complete, each
quote is looked up (line-break hyphens either way) in its passage; a quote
found word for word in exactly one other passage is accepted there and marked
relocated, as in table verification. Each question stands alone (no chat
memory), so every answer can be checked against what it was given.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

import requests

from pipeline.evidence.quotes import resolve_quote
from pipeline.retrieval.retrievers import exclusion_reason, infer_sections

SYSTEM = (
    "You answer questions about research papers using ONLY the passages given. Passages are labelled P1, P2, ...\n"
    "Return JSON. For each passage that helps answer the question (at most 5), give: passage = its number; "
    "quote = one sentence or phrase copied EXACTLY, character for character, from that passage, that supports "
    "the answer; point = one short sentence answering the question from that quote, naming the specific "
    "items (metric, dataset or method names) and the paper. If no passage helps, return an empty list."
)
ANSWER_SCHEMA = {"type": "object", "properties": {"points": {"type": "array", "items": {
    "type": "object", "properties": {"passage": {"type": "integer"}, "quote": {"type": "string"},
                                     "point": {"type": "string"}},
    "required": ["passage", "quote", "point"]}}}, "required": ["points"]}
_TOKEN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


@dataclass
class Passage:
    number: int
    paper_id: str
    ref: int            # the paper's [n] in the comparison table
    title: str
    chunk: object       # shared.schemas.Chunk
    section: str


def select_passages(index, papers: list[dict], question: str, *, per_paper: int = 4, total: int = 8,
                    max_words: int = 1500) -> list[Passage]:
    """Best passages for the question across papers: BM25 + dense RRF within
    each paper (bibliography and acknowledgments left out), then the best
    overall, at most ``per_paper`` from one paper, within ``max_words``."""
    from rank_bm25 import BM25Okapi
    scored = []
    for paper in papers:
        corpus = index.all_chunks(paper["paper_id"])
        sections = infer_sections(corpus)
        eligible = [c for c in corpus if exclusion_reason(c, 4, sections.get(c.chunk_id)) is None]
        if not eligible:
            continue
        by_id = {c.chunk_id: c for c in eligible}
        bm25 = BM25Okapi([_TOKEN.findall(c.text.lower()) for c in eligible])
        sparse_scores = bm25.get_scores(_TOKEN.findall(question.lower()))
        sparse = [eligible[i] for i in sorted(range(len(eligible)), key=lambda i: (-sparse_scores[i], eligible[i].chunk_id))
                  if sparse_scores[i] > 0][:20]
        dense = [c for c in index.search(question, paper["paper_id"], 20 + len(corpus) - len(eligible))
                 if c.chunk_id in by_id][:20]
        scores = {}
        for ranking in (dense, sparse):
            for rank, c in enumerate(ranking, 1):
                scores[c.chunk_id] = scores.get(c.chunk_id, 0) + 1 / (60 + rank)
        best = sorted(scores, key=lambda k: (-scores[k], k))[:per_paper]
        scored += [(scores[cid], paper, by_id[cid], sections.get(cid, by_id[cid].section or "")) for cid in best]
    chosen, used = [], 0
    for score, paper, chunk, section in sorted(scored, key=lambda s: (-s[0], s[2].chunk_id)):
        words = len(chunk.text.split())
        if len(chosen) >= total or used + words > max_words:
            continue
        chosen.append((paper, chunk, section))
        used += words
    chosen.sort(key=lambda x: (x[0]["ref"], x[1].char_start))       # paper order, then reading order
    return [Passage(i, p["paper_id"], p["ref"], p["title"], c, s) for i, (p, c, s) in enumerate(chosen, 1)]


def user_prompt(question: str, passages: list[Passage]) -> str:
    blocks = [f"P{p.number} (paper [{p.ref}] {p.title}, {p.section or 'body'}):\n{' '.join(p.chunk.text.split())}"
              for p in passages]
    return "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


def parse_points(answer: str) -> list[dict] | None:
    """The points of a JSON answer, or None when it is not the expected JSON."""
    try:
        data = json.loads(answer)
    except ValueError:
        return None
    points = data.get("points") if isinstance(data, dict) else None
    if not isinstance(points, list):
        return None
    return [{"number": p.get("passage"), "quote": str(p.get("quote") or "").strip(), "point": str(p.get("point") or "").strip()}
            for p in points if isinstance(p, dict)]


_SHOWN_BREAK = re.compile(r"(?<=\w)- (?=\w)")


def _resolve(text: str, quote: str):
    """resolve_quote, also accepting "compara- tive": passages are shown to the
    model with line breaks as spaces, so a line-break hyphen reaches it as "- "."""
    found, problem = resolve_quote(text, quote, linebreak_hyphens="either")
    if found is None and _SHOWN_BREAK.search(quote):
        found, problem = resolve_quote(text, _SHOWN_BREAK.sub("-\n", quote), linebreak_hyphens="either")
    return found, problem


def check_points(points: list[dict], passages: list[Passage]) -> list[dict]:
    """Each point's quote, looked up word for word in its passage, else in exactly one other passage."""
    by_number = {p.number: p for p in passages}
    out, seen = [], set()
    for point in points:
        quote, cited = point["quote"], point["number"]
        if not quote or quote.lower() in seen:
            continue
        seen.add(quote.lower())
        item = {"number": cited, "cited_number": cited, "quote": quote, "point": point["point"],
                "verified": False, "relocated": False, "reason": None, "paper_id": None, "ref": None, "chunk_id": None}
        order = ([by_number[cited]] if cited in by_number else []) + [p for p in passages if p.number != cited]
        hits = []
        for passage in order:
            found, problem = _resolve(passage.chunk.text, quote)
            if found:
                hits.append((passage, found))
                if passage.number == cited:
                    break
            elif problem != "missing" and passage.number == cited:
                item["reason"] = "quote_ambiguous"
        if hits and (hits[0][0].number == cited or len(hits) == 1):
            passage, found = hits[0]
            item.update(number=passage.number, verified=True, relocated=passage.number != cited, reason=None,
                        char_start=passage.chunk.char_start + found.start, char_end=passage.chunk.char_start + found.end)
        elif hits:
            item["reason"] = "quote_ambiguous"
        elif item["reason"] is None:
            item["reason"] = "quote_not_in_passage" if cited in by_number else "no_such_passage"
        passage = by_number.get(item["number"])
        if passage is not None:
            item.update(paper_id=passage.paper_id, ref=passage.ref, chunk_id=passage.chunk.chunk_id)
        out.append(item)
    return out


def passage_view(p: Passage) -> dict:
    return {"number": p.number, "paper_id": p.paper_id, "ref": p.ref, "title": p.title, "section": p.section,
            "chunk_id": p.chunk.chunk_id, "text": " ".join(p.chunk.text.split())}


def ollama_chat_stream(system: str, user: str, *, base_url: str, model: str, timeout: float,
                       num_predict: int = 700, answer_format: dict | None = ANSWER_SCHEMA):
    """Yield the answer text piece by piece from Ollama's streaming /api/chat."""
    payload = {"model": model, "stream": True, **({"format": answer_format} if answer_format else {}),
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
               "options": {"temperature": 0, "seed": 42, "num_ctx": 8192, "num_predict": num_predict}}
    with requests.post(base_url.rstrip("/") + "/api/chat", json=payload, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            data = json.loads(line)
            piece = (data.get("message") or {}).get("content")
            if piece:
                yield piece
            if data.get("done"):
                break


def answer_events(question: str, passages: list[Passage], chat_stream):
    """NDJSON-ready events: passages, the answer as it is written, then the checked citations."""
    yield {"type": "passages", "passages": [passage_view(p) for p in passages]}
    if not passages:
        yield {"type": "done", "answer": "", "citations": [], "verified": 0, "cited": 0, "seconds": 0,
               "note": "no_passages"}
        return
    started, parts = time.perf_counter(), []
    try:
        for piece in chat_stream(SYSTEM, user_prompt(question, passages)):
            parts.append(piece)
            yield {"type": "token", "text": piece}
    except Exception as exc:  # never forward raw provider text
        yield {"type": "error", "message": f"model call failed ({type(exc).__name__})"}
        return
    answer = "".join(parts)
    points = parse_points(answer)
    if points is None:
        yield {"type": "error", "message": "the model did not return the expected JSON answer"}
        return
    citations = check_points(points, passages)
    text = "\n".join(f"- {c['point']}" for c in citations if c["point"])
    yield {"type": "done", "answer": text, "citations": citations,
           "verified": sum(c["verified"] for c in citations), "cited": len(citations),
           "seconds": round(time.perf_counter() - started, 1), **({} if points else {"note": "no_answer"})}
