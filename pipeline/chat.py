"""Ask a question about a project's papers; every quote in the answer is checked.

The question is answered only from numbered passages of the project's
finished papers. The model must quote exact words for each claim, written as
"exact words" (P2), where P2 labels the passage (papers use [n] for their own
references, so passages are labelled P1, P2, ...). When the answer is complete, each quote is looked up word
for word (line-break hyphens either way) in passage n. A quote that is not
there, or an answer with no quote at all, is reported as unsupported; the
answer text itself is never changed. Each question stands alone (no chat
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
    "Write 2 to 5 short sentences. Every sentence must contain a quotation: exact words copied from one passage, "
    "in double quotes, followed by that passage's label in parentheses.\n"
    "Example: Ragas evaluates without human labels, since it \"does not rely on ground truth human "
    "annotations\" (P2). It scores answers by \"faithfulness, answer relevance and context relevance\" (P3).\n"
    "Copy the quoted words exactly, at most 30 words per quotation. Never use the papers' own reference numbers "
    "such as [12]. If the passages do not answer the question, say so in one sentence."
)
_QUOTE = re.compile(r"[\"\u201c]([^\"\u201c\u201d]{8,600})[\"\u201d]\s*[(\[]\s*P(\d{1,3})\s*[)\]]")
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


def check_citations(answer: str, passages: list[Passage]) -> list[dict]:
    """Every "quote" (Pn) in the answer, looked up word for word in passage Pn."""
    by_number = {p.number: p for p in passages}
    out = []
    for match in _QUOTE.finditer(answer):
        quote, number = match.group(1).strip(), int(match.group(2))
        passage = by_number.get(number)
        item = {"number": number, "quote": quote, "verified": False, "reason": None,
                "paper_id": passage.paper_id if passage else None, "ref": passage.ref if passage else None,
                "chunk_id": passage.chunk.chunk_id if passage else None}
        if passage is None:
            item["reason"] = "no_such_passage"
        else:
            found, problem = resolve_quote(passage.chunk.text, quote, linebreak_hyphens="either")
            if found:
                item.update(verified=True, char_start=passage.chunk.char_start + found.start,
                            char_end=passage.chunk.char_start + found.end)
            else:
                item["reason"] = "quote_not_in_passage" if problem == "missing" else "quote_ambiguous"
        out.append(item)
    return out


def passage_view(p: Passage) -> dict:
    return {"number": p.number, "paper_id": p.paper_id, "ref": p.ref, "title": p.title, "section": p.section,
            "chunk_id": p.chunk.chunk_id, "text": " ".join(p.chunk.text.split())}


def ollama_chat_stream(system: str, user: str, *, base_url: str, model: str, timeout: float,
                       num_predict: int = 512):
    """Yield the answer text piece by piece from Ollama's streaming /api/chat."""
    payload = {"model": model, "stream": True,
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
    citations = check_citations(answer, passages)
    yield {"type": "done", "answer": answer, "citations": citations,
           "verified": sum(c["verified"] for c in citations), "cited": len(citations),
           "seconds": round(time.perf_counter() - started, 1)}
