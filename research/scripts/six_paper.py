"""Run the six Level 2 papers through V2 in a dedicated persistent collection."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4
from xml.etree import ElementTree

import requests
from filelock import FileLock

from pipeline.acquisition.source import LiteratureSource, from_bytes
from pipeline.extraction.profiles import local_client
from pipeline.extraction.selection import schema
from pipeline.retrieval.index import BGEEncoder, ChromaIndex, MODEL, MODEL_REVISION
from pipeline.service import EvidencePipeline
from shared.interfaces import AcquiredDocument
from shared.schemas import ExtractedPaper, Paper
from src.evidence.acquire import fetch


ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "research/configs/six_paper_level2.json"
OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "qwen2.5:7b"
PROFILES = {
    "representation_profile": "semantic_v1",
    "retrieval": "table_aware_v1",
    "context_mode": "relationship_v1",
    "extraction_mode": "selection_v1",
}
STAGES = ("acquisition", "parsing", "indexing", "retrieval", "context", "extraction", "verification")
SOURCE_IDENTITY_FIELDS = (
    "source", "selected_url", "representation", "source_version",
    "document_sha256", "abstract_sha256", "acquisition_status",
)
EXPECTED_IDS = (
    "2009dbb5f2903221c2452ecde1d9b5be2fb5fcfd",
    "ef1e4a1671918fbed15a7a0e3996fe3dbd8bffc4",
    "0549e2e9e6bec759723fded85a49c2c076b6a978",
    "c1e75f6f1819ef2b0ebad2f9f4b290cc7c4a3b65",
    "18ded60eea5012332f14e542be7282525cda2632",
    "f3b06a91470232d1587b194e2bc82fa9a50f3c9f",
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def json_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def write_json(path, value):
    pending = path.with_suffix(".json.tmp")
    pending.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                       encoding="utf-8")
    pending.replace(path)


def load_corpus(path=CORPUS):
    corpus = read_json(path)
    papers = [Paper.model_validate(row) for row in corpus["papers"]]
    if tuple(paper.paper_id for paper in papers) != EXPECTED_IDS:
        raise ValueError("expected exactly the six canonical Level 2 IDs in their recorded order")
    return corpus, papers


def public_json(url, provider, attempts):
    response = fetch(url, accept="application/json", cap_bytes=1_000_000, timeout=12)
    attempt = {"provider": provider, "http_status": response.get("http_status")}
    attempts.append(attempt)
    if not response.get("ok"):
        attempt["error"] = response.get("error", "fetch_failed").split(":", 1)[0]
        return {}
    if response["http_status"] != 200:
        return {}
    try:
        value = json.loads(response["body"])
    except ValueError:
        attempt["error"] = "invalid_json"
        return {}
    return value if isinstance(value, dict) else {}


def enrich_metadata(paper, attempts):
    fields = "paperId,title,abstract,authors,year,venue,openAccessPdf"
    s2 = public_json(f"https://api.semanticscholar.org/graph/v1/paper/{paper.paper_id}?fields={fields}",
                     "semantic_scholar", attempts)
    update = {}
    source = None
    if s2.get("paperId") == paper.paper_id:
        update = {name: s2[name] for name in ("abstract", "authors", "year", "venue", "openAccessPdf")
                  if s2.get(name)}
        if update.get("abstract"):
            source = "semantic_scholar"
    elif s2:
        attempts[-1]["error"] = "paper_id_mismatch"

    doi = paper.externalIds["DOI"]
    if not source or not update.get("authors"):
        work = public_json(f"https://api.openalex.org/works/https://doi.org/{doi}", "openalex", attempts)
        if str(work.get("doi", "")).casefold() == f"https://doi.org/{doi}".casefold():
            if not update.get("authors"):
                update["authors"] = [{"name": entry["author"]["display_name"]}
                                     for entry in work.get("authorships", [])
                                     if entry.get("author", {}).get("display_name")]
            if not update.get("year") and work.get("publication_year"):
                update["year"] = work["publication_year"]
            if not source and work.get("abstract_inverted_index"):
                words = sorted((position, word) for word, positions in work["abstract_inverted_index"].items()
                               for position in positions)
                if [position for position, _ in words] == list(range(len(words))):
                    update["abstract"] = " ".join(word for _, word in words)
                    source = "openalex"
        elif work:
            attempts[-1]["error"] = "doi_mismatch"

    item = getattr(paper, "institutional_item", None)
    if item and not source:
        entry = public_json(f"https://dl.lib.uom.lk/server/api/core/items/{item}",
                            "university_of_moratuwa", attempts)
        if item in (entry.get("id"), entry.get("uuid")):
            values = entry.get("metadata", {}).get("dc.description.abstract", [])
            if values and values[0].get("value"):
                update["abstract"] = values[0]["value"]
                source = "university_of_moratuwa"
        elif entry:
            attempts[-1]["error"] = "item_id_mismatch"

    return Paper.model_validate({**paper.model_dump(), **update}), source


def source_version(document):
    if not document.data:
        return None
    if document.paper.representation_type == "pdf" and document.paper.externalIds.get("ArXiv"):
        import fitz

        arxiv = re.escape(document.paper.externalIds["ArXiv"])
        with fitz.open(stream=document.data, filetype="pdf") as pdf:
            match = re.search(rf"arXiv:\s*({arxiv}v\d+)\b", pdf[0].get_text(), re.IGNORECASE)
        return match.group(1) if match else None
    if document.paper.representation_type == "jats_xml":
        try:
            xml = ElementTree.fromstring(document.data)
        except ElementTree.ParseError:
            return None
        return xml.findtext(".//{*}article-meta/{*}article-version")
    return None


def acquire(paper, source, details):
    paper, abstract_source = enrich_metadata(paper, details["metadata_attempts"])
    document = source.acquire(paper)
    candidates = list(getattr(document.paper, "acquisition_candidates", []))

    # Explicit known publisher fallback for selected papers when resolution fails.
    fallback_url = getattr(paper, "publisher_pdf_url", None)
    if not document.data and fallback_url and not any(c.get("url") == fallback_url for c in candidates):
        response = fetch(fallback_url, timeout=20)
        attempt = {"url": fallback_url, "source": "publisher", "representation_type": "pdf",
                   "http_status": response.get("http_status")}
        candidates.append(attempt)
        if response.get("ok") and response.get("http_status") == 200:
            replacement = from_bytes(paper, response["body"], "pdf", source="publisher")
            attempt.update(identity_passed=replacement.paper.identity_validation["passed"],
                           content_passed=replacement.paper.content_validation["passed"],
                           identity_reason=replacement.paper.identity_validation["reason"],
                           content_reason=replacement.paper.content_validation["reason"],
                           document_sha256=replacement.paper.document_sha256)
            if replacement.data:
                document = replacement
        elif not response.get("ok"):
            attempt["result"] = response.get("error", "fetch_failed").split(":", 1)[0]

    acquired = document.paper
    accepted = next((c for c in reversed(candidates) if c.get("identity_passed") and c.get("content_passed")), {})
    if document.data:
        representation_source = getattr(acquired, "pdf_source", None)
    elif acquired.abstract:
        representation_source = abstract_source
        # The parser projects the paper's provider into every indexed source reference.
        acquired = Paper.model_validate({**acquired.model_dump(), "pdf_source": abstract_source})
        document = AcquiredDocument(acquired, None)
    else:
        representation_source = None
    for candidate in candidates:
        if candidate.get("result", "").startswith("fetch_failed:"):
            candidate["result"] = ":".join(candidate["result"].split(":", 2)[:2])
    details.update(source=representation_source, selected_url=accepted.get("url"),
                   representation=acquired.representation_type, source_version=source_version(document),
                   acquisition_status=acquired.acquisition_status,
                   document_sha256=getattr(acquired, "document_sha256", None),
                   abstract_sha256=hashlib.sha256(acquired.abstract.encode()).hexdigest()
                   if acquired.representation_type == "abstract" and acquired.abstract else None,
                   identity_validation=acquired.identity_validation, content_validation=acquired.content_validation,
                   candidates=candidates)
    return document


class LocalModelUnavailable(ConnectionError):
    pass


class BoundedLocalExtraction:
    generation_profile = "bounded"

    def __init__(self):
        self.client = local_client("bounded", model=OLLAMA_MODEL, base_url=OLLAMA_URL, schema_factory=schema)
        self.unload_error = None
        self.configuration = {
            "provider": "ollama", "model": OLLAMA_MODEL, "base_url": OLLAMA_URL,
            "generation_profile": "bounded", "context_tokens": self.client.num_ctx,
            "output_tokens": self.client.output_tokens, "timeout_seconds": self.client.timeout,
            "max_candidates_per_field": self.client.max_candidates_per_field,
            "seed": 42, "temperature": 0, "available": False, "digest": None,
        }
        try:
            response = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5, allow_redirects=False)
            response.raise_for_status()
            for model in response.json().get("models", []):
                if model.get("name") == OLLAMA_MODEL:
                    self.configuration.update(available=True, digest=model.get("digest"))
                    break
        except (requests.RequestException, ValueError) as exc:
            self.configuration["probe_error"] = type(exc).__name__

    def unload(self):
        self.unload_error = None
        if not self.configuration["available"]:
            return True
        try:
            response = requests.post(f"{OLLAMA_URL}/api/generate", timeout=12, allow_redirects=False,
                                     json={"model": OLLAMA_MODEL, "keep_alive": 0})
            response.raise_for_status()
        except requests.RequestException as exc:
            self.unload_error = type(exc).__name__
        return self.unload_error is None

    def complete(self, system, user):
        if not self.configuration["available"]:
            raise LocalModelUnavailable("configured model unavailable in local Ollama")
        # Run one local request at a time and release residency before the next BGE load.
        try:
            return self.client.complete(system, user)
        finally:
            self.unload()


def chunk_digest(chunks):
    return hashlib.sha256("\n".join(chunk.model_dump_json() for chunk in chunks).encode()).hexdigest()


def check_references(result, chunks):
    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    references = [ref for values in result.fields.values() for value in values
                  if value.final == "RETURNED" for ref in value.source_refs]
    for ref in references:
        chunk = by_id.get(ref.chunk_id)
        if (chunk is None or chunk.paper_id != result.paper_id or ref.paper_id != chunk.paper_id
                or ref.block_id != chunk.block_id or ref.source != chunk.source
                or ref.page_or_node != chunk.page_or_node or ref.representation != chunk.representation
                or not chunk.char_start <= ref.char_start <= ref.char_end <= chunk.char_end):
            raise ValueError(f"returned evidence does not resolve to an indexed source for {result.paper_id}")
    return len(references)


def checkpoint_path(output, position, paper_id):
    return output / "checkpoints" / f"{position:02d}-{paper_id}.json"


def source_fingerprint(summary):
    provenance = summary["provenance"]
    return json_digest({
        "paper_id": summary["paper_id"], "externalIds": summary["externalIds"],
        "source": {field: provenance.get(field) for field in SOURCE_IDENTITY_FIELDS},
    })


def read_checkpoints(papers, output, manifest, index):
    completed = manifest["papers"]
    pending = manifest.get("pending_checkpoint")
    authorized = [*completed, pending] if pending is not None else completed
    if len(authorized) > len(papers):
        raise ValueError("checkpoint manifest exceeds the approved corpus")
    records, entries = [], []
    for position, (paper, entry) in enumerate(zip(papers, authorized), 1):
        path = checkpoint_path(output, position, paper.paper_id)
        if (entry.get("paper_id") != paper.paper_id or entry.get("externalIds") != paper.externalIds
                or entry.get("checkpoint") != path.relative_to(output).as_posix()):
            raise ValueError(f"manifest checkpoint identity differs from the approved input for {paper.paper_id}")
        if not path.is_file():
            if position > len(completed):
                break  # The manifest reserved this entry before its checkpoint was published.
            raise ValueError(f"committed checkpoint is missing for {paper.paper_id}")
        checkpoint = read_json(path)
        if checkpoint.get("run_id") != manifest["run_id"]:
            raise ValueError(f"checkpoint run ID mismatch for {paper.paper_id}")
        if checkpoint.get("input_manifest_sha256") != manifest["input_manifest_sha256"]:
            raise ValueError(f"checkpoint input manifest mismatch for {paper.paper_id}")
        summary = checkpoint["paper"]
        result = ExtractedPaper.model_validate(checkpoint["result"])
        if (checkpoint.get("paper_id") != paper.paper_id or result.paper_id != paper.paper_id
                or summary.get("paper_id") != paper.paper_id or summary.get("externalIds") != paper.externalIds):
            raise ValueError(f"checkpoint paper identity differs from the approved input for {paper.paper_id}")
        fingerprint = source_fingerprint(summary)
        if (checkpoint.get("source_fingerprint") != fingerprint or entry.get("source_fingerprint") != fingerprint
                or source_fingerprint(entry) != fingerprint):
            raise ValueError(f"checkpoint source fingerprint mismatch for {paper.paper_id}")
        if entry.get("checkpoint_sha256") != json_digest(checkpoint):
            raise ValueError(f"checkpoint payload differs from the run manifest for {paper.paper_id}")

        chunks = index.all_chunks(paper.paper_id)
        if len(chunks) != entry["chunk_count"] or chunk_digest(chunks) != entry["chunk_payload_sha256"]:
            raise ValueError(f"checkpoint and persistent index disagree for {paper.paper_id}")
        check_references(result, chunks)
        records.append(result.model_dump(mode="json"))
        entries.append(entry)
    if len(list((output / "checkpoints").glob("*.json"))) != len(entries):
        raise ValueError("unregistered checkpoints found outside the approved run prefix")
    return records, entries


def run_batch(papers, output, manifest, source, index, llm, *, acquire_document=acquire, resume=False):
    pipeline = EvidencePipeline(source, index, llm, **PROFILES)
    records = []
    if resume:
        records, entries = read_checkpoints(papers, output, manifest, index)
        manifest["papers"] = entries
        manifest.pop("pending_checkpoint", None)
        manifest.pop("interruption", None)
        write_json(output / "manifest.json", manifest)

    completed = len(records)
    if completed < len(papers) and manifest["encoder"]["device"] == "cuda":
        if hasattr(llm, "unload") and not llm.unload():
            manifest["interruption"] = {"stage": "ollama_unload", "code": llm.unload_error}
            write_json(output / "manifest.json", manifest)
            return False
    for position, paper in enumerate(papers, 1):
        if position <= completed:
            continue
        if resume and index.all_chunks(paper.paper_id):
            # The previous process may have indexed this paper before checkpointing it.
            index.replace_paper(paper.paper_id, [])
        print(f"[{position}/{len(papers)}] {paper.paper_id} {paper.title}", flush=True)
        provenance = {"metadata_attempts": [], "source": None, "selected_url": None, "representation": "none",
                      "source_version": None, "document_sha256": None, "abstract_sha256": None,
                      "identity_validation": {}, "content_validation": {}, "candidates": []}
        started = perf_counter()
        try:
            document = acquire_document(paper, source, provenance)
        except Exception as exc:
            result = ExtractedPaper(paper_id=paper.paper_id, acquisition_status="FAILED",
                                    status="ACQUISITION_FAILED",
                                    errors=[{"stage": "acquisition", "code": type(exc).__name__}])
            acquisition_ms = (perf_counter() - started) * 1000
        else:
            acquisition_ms = (perf_counter() - started) * 1000
            index.query_trace.clear()
            result = pipeline.run(paper, document)
        result.trace.setdefault("stage_ms", {})["acquisition"] = acquisition_ms
        provenance["acquisition_status"] = result.acquisition_status
        chunks = index.all_chunks(paper.paper_id)
        reference_count = check_references(result, chunks)
        failed_stages = {error["stage"] for error in result.errors}
        stage_outcomes = {stage: ("failed" if stage in failed_stages else "completed"
                                  if stage in result.trace["stage_ms"] else "not_reached")
                          for stage in STAGES}
        summary = {
            "paper_id": paper.paper_id, "title": paper.title, "externalIds": paper.externalIds,
            "provenance": provenance, "status": result.status, "errors": result.errors,
            "chunk_count": len(chunks), "chunk_payload_sha256": chunk_digest(chunks),
            "returned_source_reference_count": reference_count,
            "stage_ms": result.trace["stage_ms"], "stage_outcomes": stage_outcomes,
        }
        record = ExtractedPaper.model_validate(result.model_dump()).model_dump(mode="json")
        path = checkpoint_path(output, position, paper.paper_id)
        checkpoint = {
            "run_id": manifest["run_id"], "paper_id": paper.paper_id,
            "input_manifest_sha256": manifest["input_manifest_sha256"],
            "source_fingerprint": source_fingerprint(summary), "paper": summary, "result": record,
        }
        # Authorize the digest before publishing the checkpoint so resume can
        # validate it even if the process stops before the final manifest write.
        manifest["pending_checkpoint"] = {
            **summary, "checkpoint": path.relative_to(output).as_posix(),
            "source_fingerprint": checkpoint["source_fingerprint"], "checkpoint_sha256": json_digest(checkpoint),
        }
        write_json(output / "manifest.json", manifest)
        write_json(path, checkpoint)
        manifest["papers"].append(manifest.pop("pending_checkpoint"))
        write_json(output / "manifest.json", manifest)
        records.append(record)
        print(f"  {result.acquisition_status} / {result.status}, {len(chunks)} chunks", flush=True)
        # A model timeout can leave allocation in Ollama. The next run can choose CPU.
        if position < len(papers) and manifest["encoder"]["device"] == "cuda" and getattr(llm, "unload_error", None):
            manifest["interruption"] = {"stage": "ollama_unload", "code": llm.unload_error}
            write_json(output / "manifest.json", manifest)
            return False

    if tuple(record["paper_id"] for record in records) != EXPECTED_IDS:
        raise ValueError("batch result order or identity is inconsistent")
    write_json(output / "evidence_results.json", records)
    manifest["state"] = "processed"
    write_json(output / "manifest.json", manifest)
    return True


def verify_index(index, manifest, results):
    paper_ids = tuple(paper["paper_id"] for paper in manifest["papers"])
    if paper_ids != EXPECTED_IDS or tuple(result.paper_id for result in results) != EXPECTED_IDS:
        raise ValueError("manifest and result identities must match the ordered six-paper corpus")
    counts = {}
    incomplete_papers = []
    dimensions = manifest["encoder"].get("dimensions")
    try:
        for paper, result in zip(manifest["papers"], results, strict=True):
            paper_id = result.paper_id
            chunks = index.all_chunks(paper_id)
            counts[paper_id] = len(chunks)
            ids = [chunk.chunk_id for chunk in chunks]
            if len(chunks) != paper["chunk_count"] or chunk_digest(chunks) != paper["chunk_payload_sha256"]:
                raise ValueError(f"persisted chunk payload mismatch for {paper_id}")
            parsed_ids = result.trace.get("chunk_ids", [])
            if len(set(ids)) != len(ids) or any(chunk.paper_id != paper_id for chunk in chunks):
                raise ValueError(f"duplicate or cross-paper indexed chunk for {paper_id}")
            source = paper.get("provenance", {}).get("source")
            if source and any(chunk.source != source for chunk in chunks):
                raise ValueError(f"persisted source provider mismatch for {paper_id}")
            if result.status == "INDEXING_FAILED":
                if not set(ids) <= set(parsed_ids):
                    raise ValueError(f"unexpected indexed chunks after failure for {paper_id}")
                if ids != parsed_ids:
                    incomplete_papers.append(paper_id)
            elif ids != parsed_ids:
                raise ValueError(f"not all parsed chunks were indexed for {paper_id}")
            if dimensions and chunks:
                import numpy as np

                vectors = np.asarray(index.collection.get(ids=ids, include=["embeddings"])["embeddings"])
                if (vectors.shape != (len(ids), dimensions) or not np.isfinite(vectors).all()
                        or not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=0.005)):
                    raise ValueError(f"invalid normalized persisted vectors for {paper_id}")
            check_references(result, chunks)
            hits = index.search("research methods and results", paper_id, 3)
            if len(hits) != min(len(chunks), 3) or any(hit.chunk_id not in ids or hit.paper_id != paper_id
                                                      for hit in hits):
                raise ValueError(f"paper-scoped retrieval mismatch for {paper_id}")
        if index.collection.count() != sum(counts.values()):
            raise ValueError("collection contains unexpected records")
    finally:
        index.release_encoder()
    return {"reopened": True, "collection": index.collection.name, "total_chunks": sum(counts.values()),
            "paper_chunk_counts": counts, "paper_scoped_search": True,
            "embedding_dimensions": dimensions, "incomplete_indexing": incomplete_papers,
            "searched_nonempty_papers": sum(count > 0 for count in counts.values())}


def run_locations(run_id):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", run_id):
        raise ValueError("run ID must contain only ASCII letters, digits, underscores and hyphens")
    output = ROOT / "outputs" / "six-paper" / run_id
    index = ROOT / "data" / "six-paper" / run_id / "chroma"
    if output.resolve() != output or index.resolve() != index:
        raise ValueError("run paths must resolve to their dedicated repository locations")
    return output, index


def reopen_index(index_path, project_id, manifest, device):
    import chromadb

    if not (index_path / "chroma.sqlite3").is_file():
        raise FileNotFoundError("dedicated persistent index is missing")
    expected_name = "rgpt_v2_" + hashlib.sha256(project_id.encode()).hexdigest()[:24]
    if manifest["project_id"] != project_id or manifest["collection"] != expected_name:
        raise ValueError("run collection identity mismatch")
    client = chromadb.PersistentClient(path=str(index_path))
    client.get_collection(expected_name)
    return ChromaIndex(project_id, index_path, BGEEncoder(device), client)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", default=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8])
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true", help="reopen and verify a completed run by ID")
    mode.add_argument("--resume", action="store_true", help="continue a run from its completed checkpoints")
    args = parser.parse_args()
    output, index_path = run_locations(args.run_id)
    project_id = "six-paper-" + args.run_id
    if (args.verify or args.resume) and not (output / "manifest.json").is_file():
        raise FileNotFoundError("six-paper run manifest is missing")
    if args.verify:
        with FileLock(output / "run.lock", timeout=0):
            manifest = read_json(output / "manifest.json")
            records = read_json(output / "evidence_results.json")
            if manifest["state"] not in ("processed", "verified"):
                raise ValueError("invalid run manifest for index verification")
            index = reopen_index(index_path, project_id, manifest, args.device)
            verification = verify_index(index, manifest, [ExtractedPaper.model_validate(row) for row in records])
            manifest.update(state="verified", index_verification=verification)
            write_json(output / "manifest.json", manifest)
            print(json.dumps(verification, indent=2))
        return 0

    corpus, papers = load_corpus()
    if args.resume:
        with FileLock(output / "run.lock", timeout=0):
            manifest = read_json(output / "manifest.json")
            if manifest.get("run_id") != args.run_id or manifest.get("input_manifest_sha256") != json_digest(corpus):
                raise ValueError("resume requires the original run ID and approved input manifest")
            llm = BoundedLocalExtraction()
            if (manifest["state"] != "running" or manifest["paper_ids"] != list(EXPECTED_IDS)
                    or manifest["encoder"]["device"] != args.device or manifest["llm"] != llm.configuration):
                raise ValueError("resume requires an unfinished run with the same corpus and model settings")
            index = reopen_index(index_path, project_id, manifest, args.device)
            return 0 if run_batch(papers, output, manifest, LiteratureSource(output / "acquisition"),
                                  index, llm, resume=True) else 2
    if output.exists() or index_path.parent.exists():
        raise FileExistsError("choose a fresh six-paper run ID")
    (output / "checkpoints").mkdir(parents=True, exist_ok=False)
    with FileLock(output / "run.lock", timeout=0):
        return start_run(args, output, index_path, project_id, corpus, papers)


def start_run(args, output, index_path, project_id, corpus, papers):
    llm = BoundedLocalExtraction()
    manifest = {
        "run_id": args.run_id, "run_type": "current_acquisition", "state": "running",
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "corpus": {k: v for k, v in corpus.items() if k != "papers"},
        "input_manifest_sha256": json_digest(corpus),
        "paper_ids": list(EXPECTED_IDS), "project_id": project_id,
        "index_location": index_path.relative_to(ROOT).as_posix(),
        "encoder": {"model": MODEL, "revision": MODEL_REVISION, "device": args.device, "local_only": True,
                    "dimensions": 1024, "normalize_embeddings": True, "max_sequence_length": 1024},
        "llm": llm.configuration, "profiles": PROFILES, "papers": [],
    }
    write_json(output / "manifest.json", manifest)
    index_path.parent.mkdir(parents=True, exist_ok=False)
    encoder = BGEEncoder(args.device)
    index = ChromaIndex(project_id, index_path, encoder)
    manifest["collection"] = index.collection.name
    manifest["embedding_signature"] = index.collection.metadata["embedding_signature"]
    write_json(output / "manifest.json", manifest)
    return 0 if run_batch(papers, output, manifest, LiteratureSource(output / "acquisition"), index, llm) else 2


if __name__ == "__main__":
    sys.exit(main())
