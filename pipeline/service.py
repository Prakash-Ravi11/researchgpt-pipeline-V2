"""One connected acquisition-to-verified-record service, independent of HTTP."""
from __future__ import annotations

import time

from shared.interfaces import AcquiredDocument
from shared.schemas import Chunk, ExtractedPaper, FieldValue, Paper, EvidenceBundle
from pipeline.evidence.verification import QUOTE_MATCHING, verify_candidate
from pipeline.extraction.context import current_context
from pipeline.extraction.prompt import FIELD_SETS, system_prompt
from pipeline.parsing.documents import process
from pipeline.retrieval.retrievers import (FiveQueryRetriever, HybridRetriever, HybridV2Retriever,
                                           SectionsRerankRetriever, SectionsRetriever, TableAwareRetriever,
                                           scored_records)


def corpus_digest(chunks) -> str:
    import hashlib
    return hashlib.sha256("\n".join(c.model_dump_json() for c in chunks).encode()).hexdigest()


def verify_fields(field_names, parsed: dict, paper: Paper, delivered, corpus, quote_matching: str = "strict_v1"):
    """Quotation-mode verification of every candidate, one list per field."""
    fields = {}
    for name in field_names:
        fields[name] = [verify_candidate(name, c, paper, delivered, corpus, quote_matching) for c in parsed.get(name, [])]
        fields[name] = fields[name] or [FieldValue(field=name, abstain_reason="missing_evidence", verification_state="UNAVAILABLE")]
    return fields


def unfinished_fields(names) -> dict:
    """Fields a cut-off model answer never reached."""
    return {name: [FieldValue(field=name, abstain_reason="model_output_cut_off")] for name in names}


def verify_saved(saved: dict, field_names, paper: Paper, corpus, quote_matching: str):
    """Verify saved model answers again. A field answered by a later re-ask is
    checked against the passages that re-ask delivered (saved["field_inputs"])."""
    delivered = [Chunk.model_validate(c) for c in saved["delivered_chunks"]]
    fields = verify_fields(field_names, saved["candidates"], paper, delivered, corpus, quote_matching)
    fields.update(unfinished_fields(n for n in saved.get("unfinished_fields", []) if n in fields))
    for name, inputs in (saved.get("field_inputs") or {}).items():
        if name in fields:
            own = [Chunk.model_validate(c) for c in inputs["delivered_chunks"]]
            fields.update(verify_fields([name], {name: inputs["candidates"]}, paper, own, corpus, quote_matching))
    return fields


def result_status(fields) -> str:
    values = [v for vs in fields.values() for v in vs]
    return "COMPLETE" if all(v.final == "RETURNED" for v in values) else (
        "PARTIAL" if any(v.final == "RETURNED" for v in values) else "ABSTAINED")


RETRIEVAL_MODES = {"five_query": FiveQueryRetriever, "hybrid": HybridRetriever, "hybrid_v2": HybridV2Retriever,
                   "table_aware_v1": TableAwareRetriever, "sections_v1": SectionsRetriever,
                   "sections_rerank_v1": SectionsRerankRetriever}

# Steps run() reports, in order, through the optional on_stage callback.
PIPELINE_STEPS = ("acquisition", "parsing", "indexing", "retrieval", "context", "extraction", "verification")


class EvidencePipeline:
    def __init__(self, source, index, llm, *, retrieval: str = "five_query", context_mode: str = "current",
                 max_words: int = 2500, context_builder=None, representation_profile: str = "baseline",
                 extraction_mode: str = "quotation", field_set: str = "baseline",
                 quote_matching: str = "strict_v1"):
        if retrieval not in RETRIEVAL_MODES:
            raise ValueError("unknown retrieval mode")
        if context_mode != "current" and context_builder is None and context_mode!="relationship_v1":
            raise ValueError("context configuration unavailable")
        self.source, self.index, self.llm = source, index, llm
        self.on_stage = None  # optional callable(step); progress reporting only
        # Opt-in: skip re-embedding when the index already holds exactly these
        # chunks (a paper resumed with its Kaggle answer was indexed when prepared).
        self.reuse_index = False
        self.retriever = RETRIEVAL_MODES[retrieval](index)
        self.context_builder = context_builder or (lambda cs: current_context(cs, max_words))
        self.context_mode, self.retrieval = context_mode, retrieval
        self.representation_profile = representation_profile
        if extraction_mode not in ("quotation","selection_v1"):
            raise ValueError("unknown extraction mode")
        if (context_mode=="relationship_v1") != (extraction_mode=="selection_v1"):
            raise ValueError("relationship context requires source selection")
        self.extraction_mode=extraction_mode
        if quote_matching not in QUOTE_MATCHING:
            raise ValueError("unknown quote matching")
        if quote_matching != "strict_v1" and extraction_mode != "quotation":
            raise ValueError("quote matching rules apply to quotation extraction only")
        self.quote_matching = quote_matching
        if field_set not in FIELD_SETS:
            raise ValueError("unknown field set")
        if field_set != "baseline" and extraction_mode != "quotation":
            raise ValueError("non-baseline field sets require quotation extraction")
        self.field_set, self.fields = field_set, FIELD_SETS[field_set]
        if hasattr(llm, "fields"):
            llm.fields = self.fields
        if hasattr(self.retriever, "fields"):
            self.retriever.fields = self.fields

    def _report(self, stage: str) -> None:
        if self.on_stage is not None:
            try:
                self.on_stage(stage)
            except Exception:  # progress reporting must never fail a run
                pass

    def _index_holds(self, paper_id: str, chunks) -> bool:
        """True if the index stores exactly these chunks (text, offsets, IDs) for the paper."""
        stored = getattr(self.index, "all_chunks", None)
        if stored is None:
            return False
        try:
            return corpus_digest(stored(paper_id)) == corpus_digest(chunks)
        except Exception:  # an unreadable index is simply rebuilt
            return False

    def reask(self, paper: Paper, previous: ExtractedPaper, fields: list[str], base_job_id: str) -> ExtractedPaper:
        """Ask the model again for some fields of a finished quotation-mode result."""
        if self.extraction_mode != "quotation":
            raise ValueError("re-asking applies to quotation extraction only")
        from pipeline.reask import reask
        return reask(self, paper, previous, fields, base_job_id)

    def run(self, paper: Paper, document: AcquiredDocument | None = None) -> ExtractedPaper:
        trace = {"retrieval": self.retrieval, "context_mode": self.context_mode, "stage_ms": {},
                 "representation_profile": self.representation_profile,
                 "extraction_mode":self.extraction_mode, "field_set": self.field_set,
                 "quote_matching": self.quote_matching,
                 "generation_profile": getattr(self.llm, "generation_profile", "custom_or_default")}
        started = time.perf_counter()
        stage = "acquisition"
        bundles = []
        encoder_released = False
        def release_encoder():
            nonlocal encoder_released
            if not encoder_released:
                release = getattr(self.index, "release_encoder", None)
                if release:
                    trace["embedding_release"] = release()
                encoder_released = True
        try:
            self._report(stage)
            t = time.perf_counter()
            requested_id = paper.paper_id
            document = document or self.source.acquire(paper)
            if document.paper.paper_id != requested_id:
                raise ValueError("source changed paper identity")
            paper = document.paper
            trace["stage_ms"][stage] = (time.perf_counter() - t) * 1000
            trace["acquisition"] = {"status": paper.acquisition_status, "representation": paper.representation_type,
                "document_sha256": getattr(paper, "document_sha256", None),
                "identity_validation": paper.identity_validation, "content_validation": paper.content_validation}
            if paper.acquisition_status in ("FAILED", "BLOCKED"):
                return ExtractedPaper(paper_id=paper.paper_id, acquisition_status=paper.acquisition_status,
                    status="ACQUISITION_FAILED", trace=trace, errors=[{"stage": stage, "code": "document_not_validated"}])
            stage, t = "parsing", time.perf_counter()
            self._report(stage)
            doc, chunks = process(document, self.representation_profile)
            bundles=[EvidenceBundle.model_validate(b) for b in doc.get("evidence_bundles",[])]
            trace["stage_ms"][stage] = (time.perf_counter() - t) * 1000
            trace["document"] = {k: v for k, v in doc.items() if k != "blocks"}
            trace["chunk_ids"] = [c.chunk_id for c in chunks]
            trace["chunk_corpus_sha256"] = corpus_digest(chunks)
            if not chunks:
                return ExtractedPaper(paper_id=paper.paper_id, acquisition_status=paper.acquisition_status,
                    status="ABSTAINED", fields={f: [FieldValue(field=f, abstain_reason="no_accessible_text")] for f in self.fields}, trace=trace)
            stage, t = "indexing", time.perf_counter()
            self._report(stage)
            if self.reuse_index and self._index_holds(paper.paper_id, chunks):
                trace["index_reused"] = True
            else:
                self.index.replace_paper(paper.paper_id, chunks)
            trace["stage_ms"][stage] = (time.perf_counter() - t) * 1000
            stage, t = "retrieval", time.perf_counter()
            self._report(stage)
            retrieved = self.retriever.retrieve(paper.paper_id, chunks)
            trace["retrieval_queries"] = list(getattr(self.index, "query_trace", []))[-5:]
            trace["retrieval_expansion"] = getattr(self.retriever, "expansion_trace", [])
            trace["retrieval_exclusions"] = getattr(self.retriever, "exclusion_trace", [])
            if getattr(self.retriever, "field_trace", None) is not None:
                trace["retrieval_fields"] = self.retriever.field_trace
                trace["retrieval_sections"] = dict(self.retriever.sections)
                if getattr(self.retriever, "rerank_trace", None):
                    trace["retrieval_rerank"] = {"model": getattr(self.retriever.reranker, "signature", "custom"),
                                                 "top": self.retriever.rerank_trace}
            records = scored_records(retrieved, self.retrieval, trace["retrieval_queries"], trace["retrieval_expansion"])
            trace["retrieval_records"] = [{**r.model_dump(exclude={"chunk"}), "chunk_id": r.chunk.chunk_id,
                                          "source_ref": r.chunk.reference().model_dump()} for r in records]
            trace["stage_ms"][stage] = (time.perf_counter() - t) * 1000
            stage, t = "context", time.perf_counter()
            self._report(stage)
            if self.extraction_mode=="selection_v1":
                from pipeline.extraction.selection import relationship_context
                context=relationship_context(retrieved,bundles)
            else:
                context = self.context_builder(retrieved)
            trace["context"] = context.trace
            trace["stage_ms"][stage] = (time.perf_counter() - t) * 1000
            # Indexing and all query embeddings are complete. Do not retain BGE
            # GPU weights while Ollama separately loads its extraction model.
            release_encoder()
            if not context.chunks:
                return ExtractedPaper(paper_id=paper.paper_id, acquisition_status=paper.acquisition_status, status="ABSTAINED",
                    fields={f: [FieldValue(field=f, abstain_reason="no_evidence_within_context_budget")] for f in self.fields}, trace=trace)
            stage, t = "extraction", time.perf_counter()
            self._report(stage)
            if self.extraction_mode=="selection_v1":
                from pipeline.extraction.selection import SYSTEM as selection_system
            else:
                selection_system=system_prompt(self.field_set)
            response = self.llm.complete(selection_system, f"Paper: {paper.title}\nAcquisition: {paper.acquisition_status}\n\n{context.text}")
            trace["model"] = response.model_dump(exclude={"content"})
            trace["stage_ms"][stage] = (time.perf_counter() - t) * 1000
            parsed = response.content
            if not any(key in parsed for key in self.fields) or any(not isinstance(parsed.get(k, []), list) for k in self.fields):
                raise ValueError("extraction response does not follow field-array schema")
            stage, t = "verification", time.perf_counter()
            self._report(stage)
            if self.extraction_mode=="selection_v1":
                from pipeline.extraction.selection import verify_selection
                fields = {}
                for name in self.fields:
                    fields[name]=[verify_selection(name,c,paper,context,chunks,bundles) for c in parsed.get(name, [])]
                    fields[name]=fields[name] or [FieldValue(field=name,abstain_reason="missing_evidence",verification_state="UNAVAILABLE")]
            else:
                # Saved so a finished paper can be verified again (e.g. under a new
                # quote-matching rule) without another model call.
                trace["verification_input"] = {"candidates": {k: parsed.get(k, []) for k in self.fields},
                                               "delivered_chunks": [c.model_dump(mode="json") for c in context.chunks]}
                fields = verify_fields(self.fields, parsed, paper, context.chunks, chunks, self.quote_matching)
                if getattr(response, "output_cut_off", False):
                    # Fields the model never reached: say so instead of "nothing found".
                    unfinished = [name for name in self.fields if name not in parsed]
                    trace["verification_input"]["unfinished_fields"] = unfinished
                    fields.update(unfinished_fields(unfinished))
            trace["stage_ms"][stage] = (time.perf_counter() - t) * 1000
            trace["total_ms"] = (time.perf_counter() - started) * 1000
            return ExtractedPaper(paper_id=paper.paper_id, acquisition_status=paper.acquisition_status,
                                  status=result_status(fields), fields=fields, trace=trace,evidence_bundles=bundles)
        except Exception as exc:
            trace["total_ms"] = (time.perf_counter() - started) * 1000
            statuses = {"acquisition": "ACQUISITION_FAILED", "parsing": "PARSING_FAILED",
                        "indexing": "INDEXING_FAILED", "retrieval": "INDEXING_FAILED"}
            # Never reflect raw HTTP errors/credentials or arbitrary provider text.
            return ExtractedPaper(paper_id=paper.paper_id, acquisition_status=paper.acquisition_status,
                status=statuses.get(stage, "EXTRACTION_FAILED"), trace=trace,
                fields={f: [FieldValue(field=f, status="FAILED", abstain_reason="stage_failed")] for f in self.fields},
                errors=[{"stage": stage, "code": type(exc).__name__}],evidence_bundles=bundles)
        finally:
            try:
                release_encoder()
            except Exception as exc:
                trace["embedding_release_error"] = type(exc).__name__
