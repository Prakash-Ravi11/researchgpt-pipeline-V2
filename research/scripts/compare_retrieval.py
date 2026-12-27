"""Retrieval-only comparison of five_query, table_aware_v1, hybrid and hybrid_v2 on real arXiv PDFs.

No LLM is called. Each paper is downloaded from arXiv, validated through the
normal upload path, parsed with one representation profile and embedded once
with the pinned BGE-M3 revision. All retrievers then search the same
index, and the same `current` 2500-word context builder decides delivery.

There are no human relevance labels here. The report gives objective proxies:
table-chunk coverage, section and document-position coverage, set overlap and,
for papers with known probes, whether chunks holding those values are
retrieved and delivered. Probes come from earlier agent-checked runs and are
not independent gold annotations.

    python -m research.scripts.compare_retrieval --output outputs/retrieval-comparison/run-01
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from pipeline.acquisition.source import from_bytes
from pipeline.extraction.context import current_context
from pipeline.parsing.documents import process
from pipeline.retrieval.index import MODEL, MODEL_REVISION, BGEEncoder, ChromaIndex
from pipeline.retrieval.retrievers import (FiveQueryRetriever, HybridRetriever, HybridV2Retriever, TableAwareRetriever,
                                           exclusion_reason)
from shared.schemas import Paper

PAPERS = [
    # Known Table 2 BLEU probes from earlier recovery runs (agent-checked).
    {"arxiv": "1706.03762v7", "probes": {"EN-DE big BLEU": "28.4", "EN-FR big BLEU": "41.8"}},
    # Full-text arXiv papers from the project's six-paper Level 2 corpus.
    {"arxiv": "2503.18174v1", "probes": {}},
    {"arxiv": "2411.07396v1", "probes": {}},
]
MODES = {"five_query": FiveQueryRetriever, "table_aware_v1": TableAwareRetriever, "hybrid": HybridRetriever,
         "hybrid_v2": HybridV2Retriever}
USER_AGENT = "researchgpt-v2-retrieval-comparison/0.1"


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def arxiv_title(arxiv_id: str) -> str:
    feed = fetch("https://export.arxiv.org/api/query?id_list=" + arxiv_id)
    entry = ET.fromstring(feed).find("{http://www.w3.org/2005/Atom}entry")
    return " ".join(entry.find("{http://www.w3.org/2005/Atom}title").text.split())


class CachingEncoder:
    """BGE-M3 with an on-disk vector cache keyed by text hash; same signature,
    so collections stay compatible with the production encoder."""
    signature = f"{MODEL}@{MODEL_REVISION}:1024:normalized"

    def __init__(self, cache_path: Path, device: str = "cpu"):
        self.inner = BGEEncoder(device=device, local_only=False)
        self.cache_path = cache_path
        self.cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
        self.encoded_texts = 0
        self.encode_seconds = 0.0

    def encode(self, texts):
        keys = [hashlib.sha256(t.encode("utf-8")).hexdigest() for t in texts]
        missing = [(k, t) for k, t in zip(keys, texts) if k not in self.cache]
        if missing:
            started = time.perf_counter()
            vectors = self.inner.encode([t for _, t in missing])
            self.encode_seconds += time.perf_counter() - started
            self.encoded_texts += len(missing)
            self.cache.update({k: v for (k, _), v in zip(missing, vectors)})
            self.cache_path.write_text(json.dumps(self.cache))
        return [self.cache[k] for k in keys]


def thirds(chunks, total):
    counts = [0, 0, 0]
    for c in chunks:
        counts[min(2, c.chunk_index * 3 // max(total, 1))] += 1
    return counts


def compare_paper(spec, out: Path, index_root: Path, encoder, profile: str):
    arxiv_id = spec["arxiv"]
    pdf_path = out / "papers" / (arxiv_id + ".pdf")
    if not pdf_path.exists():
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(fetch("https://arxiv.org/pdf/" + arxiv_id))
    data = pdf_path.read_bytes()
    title = arxiv_title(arxiv_id)
    paper = Paper(paper_id="arxiv:" + arxiv_id, title=title, externalIds={"ArXiv": arxiv_id.split("v")[0]})
    document = from_bytes(paper, data, "pdf", source="arxiv_pdf")
    if document.paper.acquisition_status != "FULL_TEXT":
        return {"arxiv": arxiv_id, "title": title, "status": "VALIDATION_FAILED"}
    _, chunks = process(document, profile)
    index = ChromaIndex("retrieval-comparison", index_root, encoder=encoder)
    before = encoder.encoded_texts, encoder.encode_seconds
    started = time.perf_counter()
    index.replace_paper(paper.paper_id, chunks)
    index_seconds = time.perf_counter() - started

    total = len(chunks)
    table_ids = {c.chunk_id for c in chunks if getattr(c, "table_id", None) or c.block_type.startswith("table")}
    sections = {c.section for c in chunks if c.section}
    probes = {name: {c.chunk_id for c in chunks if re.search(r"(?<![\d.])" + re.escape(value) + r"(?![\d])", c.text)}
              for name, value in spec["probes"].items()}
    modes = {}
    for name, cls in MODES.items():
        started = time.perf_counter()
        retriever = cls(index)
        retrieved = retriever.retrieve(paper.paper_id, chunks)
        retrieval_seconds = time.perf_counter() - started
        context = current_context(retrieved, 2500)
        delivered = context.chunks
        got, given = {c.chunk_id for c in retrieved}, {c.chunk_id for c in delivered}
        modes[name] = {
            "retrieved": len(retrieved), "delivered": len(delivered),
            "delivered_words": sum(len(c.text.split()) for c in delivered),
            "partial_chunks": len(context.trace["partial_chunk_ids"]),
            "table_chunks_retrieved": len(got & table_ids), "table_chunks_delivered": len(given & table_ids),
            "sections_retrieved": len({c.section for c in retrieved if c.section}),
            "sections_delivered": len({c.section for c in delivered if c.section}),
            "delivered_by_document_third": thirds(delivered, total),
            "probes": {p: {"chunks": len(ids), "retrieved": bool(ids & got), "delivered": bool(ids & given)}
                       for p, ids in probes.items()},
            # Same rule hybrid_v2 filters on, so hybrid_v2 scores 0 here by construction.
            "bibliography_entries_delivered": sum(exclusion_reason(c) == "bibliography_entry" for c in delivered),
            "short_fragments_delivered": sum(exclusion_reason(c) == "short_fragment" for c in delivered),
            "conclusion_delivered": any(c.section == "conclusion" for c in delivered),
            "excluded_before_ranking": len(getattr(retriever, "exclusion_trace", [])),
            "table_link_expanded": len(getattr(retriever, "expansion_trace", [])),
            "retrieval_seconds": round(retrieval_seconds, 3),
            "delivered_ids": sorted(given), "retrieved_ids": sorted(got),
        }
    names = list(MODES)
    overlap = {f"{a}~{b}": round(len(set(modes[a]["delivered_ids"]) & set(modes[b]["delivered_ids"]))
                                 / max(1, len(set(modes[a]["delivered_ids"]) | set(modes[b]["delivered_ids"]))), 3)
               for i, a in enumerate(names) for b in names[i + 1:]}
    return {"arxiv": arxiv_id, "title": title, "status": "OK", "pdf_sha256": hashlib.sha256(data).hexdigest(),
            "chunks": total, "table_chunks": len(table_ids), "sections": len(sections),
            "newly_encoded_texts": encoder.encoded_texts - before[0],
            "encode_seconds": round(encoder.encode_seconds - before[1], 1),
            "index_seconds": round(index_seconds, 1), "modes": modes, "delivered_jaccard": overlap}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profile", default="semantic_v1")
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    encoder = CachingEncoder(out / "embedding-cache.json", args.device)
    started = time.perf_counter()
    results = [compare_paper(spec, out, out / "chroma", encoder, args.profile) for spec in PAPERS]
    import torch
    report = {"kind": "retrieval_only_comparison", "llm_called": False, "relevance_labels": "none; objective proxies only",
              "model": MODEL, "revision": MODEL_REVISION, "device": args.device, "profile": args.profile,
              "context": "current, 2500 words", "torch": torch.__version__, "python": platform.python_version(),
              "total_seconds": round(time.perf_counter() - started, 1), "papers": results}
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for r in results:
        print(f"\n{r['arxiv']}  {r.get('title', '')[:60]}  chunks={r.get('chunks')} tables={r.get('table_chunks')} "
              f"encode={r.get('encode_seconds')}s")
        for name, m in r.get("modes", {}).items():
            print(f"  {name:15} retrieved={m['retrieved']:4} delivered={m['delivered']:3} "
                  f"tables {m['table_chunks_retrieved']:3}/{m['table_chunks_delivered']:3} "
                  f"sections {m['sections_retrieved']:3}/{m['sections_delivered']:3} thirds={m['delivered_by_document_third']} "
                  f"bib={m['bibliography_entries_delivered']} short={m['short_fragments_delivered']} "
                  f"concl={m['conclusion_delivered']} "
                  f"probes={ {p: (v['retrieved'], v['delivered']) for p, v in m['probes'].items()} }")
        print("  delivered Jaccard:", r.get("delivered_jaccard"))
    print("\ntotal seconds:", report["total_seconds"])


if __name__ == "__main__":
    main()
