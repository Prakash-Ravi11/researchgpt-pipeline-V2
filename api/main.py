"""Single FastAPI backend. Run uvicorn api.main:app --host 127.0.0.1 --port 8000."""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import threading
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from functools import lru_cache
from typing import Literal

from fastapi import FastAPI, HTTPException, Path as FastAPIPath, Query, Response
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pipeline.acquisition.source import LiteratureSource, from_bytes
from pipeline.chat import answer_events, ollama_chat_stream, select_passages
from pipeline.extraction.clients import HostedClient, OllamaClient
from pipeline.extraction.context import revised_context, table_aware_context
from pipeline.extraction.profiles import local_client
from pipeline.extraction.remote import RemoteModelPending, deferred_transport, replay_transport
from pipeline.retrieval.index import BGEEncoder, ChromaIndex
from pipeline.extraction.prompt import FIELD_SETS
from pipeline.service import EvidencePipeline, corpus_digest, result_status, verify_saved
from shared.schemas import Chunk, ExtractedPaper, Job, Paper
from pipeline.inference.packages import TrustedInputStore,PackageError,unpack_result,import_result
from api.review import FINISHED, UNFINISHED, CancelResponse, DeleteProjectResponse, RetryResponse, Review, ProjectSummary, build_review, current_records, download_name, render_docx, render_markdown
from api.discovery import SELECTION_METHOD, BasePaperFinder, describe_discovery_error
from api.jobs import CANCELLED, JobStore, JobWorker, ProjectBusy, QueueFull, WaitingForRemote, current_job_id


QuoteMatching = Literal["strict_v1", "linebreak_hyphen_v1", "linebreak_hyphen_refs_v1", "quote_relocation_v1",
                        "column_fit_v1"]


class ReaskSpec(BaseModel):
    """Ask the model again for these fields of the paper's newest finished result."""
    model_config = ConfigDict(extra="forbid")
    fields: list[str] = Field(min_length=1, max_length=len(FIELD_SETS["comparison_v1"]))


class ProcessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=200)
    paper: Paper
    retrieval: Literal["five_query", "hybrid", "hybrid_v2", "table_aware_v1", "sections_v1", "sections_rerank_v1"] = "five_query"
    context_mode: Literal["current", "revised", "table_aware_v1", "relationship_v1"] = "current"
    representation_profile: Literal["baseline", "table_context_v1", "accuracy_v1", "semantic_v1"] = "baseline"
    generation_profile: Literal["default", "bounded"] = "default"
    extraction_mode: Literal["quotation", "selection_v1"] = "quotation"
    field_set: Literal["baseline", "comparison_v1"] = "baseline"
    # strict_v1 is the validated baseline; compare uses column_fit_v1.
    quote_matching: QuoteMatching = "strict_v1"
    representation: Literal["pdf", "jats_xml"] | None = None
    document_base64: str | None = Field(default=None, max_length=53_333_336)
    reask: ReaskSpec | None = None
    # fail (baseline): an answer cut off at the output limit fails the paper.
    # keep_complete_fields: keep the fields finished before the cut (compare uses it).
    cut_off_output: Literal["fail", "keep_complete_fields"] = "fail"
    # local: Ollama on this computer. kaggle: the job is prepared here, then
    # waits (WAITING_KAGGLE) for the model answer from the Kaggle notebook.
    extraction_runner: Literal["local", "kaggle"] = "local"

    @model_validator(mode="after")
    def coherent_selection_context(self):
        if (self.extraction_mode=="selection_v1") != (self.context_mode=="relationship_v1"):
            raise ValueError("selection_v1 and relationship_v1 must be selected together")
        if self.field_set != "baseline" and self.extraction_mode != "quotation":
            raise ValueError("comparison_v1 requires quotation extraction")
        if self.quote_matching != "strict_v1" and self.extraction_mode != "quotation":
            raise ValueError("quote matching rules apply to quotation extraction only")
        if self.cut_off_output != "fail" and self.extraction_mode != "quotation":
            raise ValueError("keeping finished fields applies to quotation extraction only")
        if self.reask is not None:
            if self.extraction_mode != "quotation":
                raise ValueError("re-asking applies to quotation extraction only")
            if self.document_base64 is not None or self.representation is not None:
                raise ValueError("re-asking uses the indexed text, not an upload")
            unknown = set(self.reask.fields) - set(FIELD_SETS[self.field_set])
            if unknown or len(set(self.reask.fields)) != len(self.reask.fields):
                raise ValueError("re-ask fields must be distinct fields of the request's field set")
        return self


class ReaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paper_id: str = Field(min_length=1, max_length=300)
    fields: list[str] = Field(min_length=1, max_length=len(FIELD_SETS["comparison_v1"]))


class ReverifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote_matching: QuoteMatching = "column_fit_v1"
    # Papers extracted before raw answers were saved cannot be re-verified;
    # with this flag they are queued for a new model run instead.
    rerun_legacy: bool = False


class ReverifyResponse(BaseModel):
    project_id: str
    quote_matching: str
    reverified_job_ids: list[str]
    cells_before: int
    cells_after: int
    unchanged: int = 0
    needs_rerun: int = 0
    rerun_job_ids: list[str] = Field(default_factory=list)
    skipped: list[dict] = Field(default_factory=list)


class CompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=10, ge=1, le=20)
    start_year: int = Field(default=1900, ge=1600)
    end_year: int = Field(default=2026, le=2100)
    retrieval: Literal["five_query", "hybrid", "hybrid_v2", "table_aware_v1", "sections_v1", "sections_rerank_v1"] = "five_query"
    # arXiv needs no key and always has a PDF; Semantic Scholar needs S2_API_KEY to be reliable.
    source: Literal["auto", "arxiv", "openalex", "semantic_scholar"] = "auto"
    # bounded: one concise quotation per field within a 2048-token output cap,
    # which suits a comparison table with eleven fields.
    generation_profile: Literal["default", "bounded"] = "bounded"
    # kaggle: prepare the papers here and run Qwen in the Kaggle notebook.
    extraction_runner: Literal["local", "kaggle"] = "local"


class CompareResponse(BaseModel):
    project_id: str
    query: str
    selection_method: str
    papers: list[Paper]
    job_ids: list[str]
    not_queued: list[dict[str, str]] = Field(default_factory=list)


class DiscoverRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=5, ge=1, le=20)
    start_year: int = Field(default=1900, ge=1600)
    end_year: int = Field(default=2026, le=2100)


KAGGLE_BATCH_FORMAT = "rgpt-kaggle-batch-v1"
KAGGLE_RESULTS_FORMAT = "rgpt-kaggle-results-v1"


class KaggleAnswer(BaseModel):
    model_config = ConfigDict(extra="ignore")
    job_id: str = Field(min_length=1, max_length=64)
    request_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    response: dict | None = None        # Ollama's /api/chat response, unchanged
    error: str | None = Field(default=None, max_length=2000)
    seconds: float | None = None


class KaggleResults(BaseModel):
    model_config = ConfigDict(extra="ignore")
    format: Literal["rgpt-kaggle-results-v1"]
    project_id: str = Field(min_length=1, max_length=200)
    runner: dict = Field(default_factory=dict)   # Ollama version, GPU name
    results: list[KaggleAnswer] = Field(max_length=500)


class KaggleImportResponse(BaseModel):
    project_id: str
    imported: list[str]
    skipped: list[dict[str, str]] = Field(default_factory=list)


def _runner_info(runner: dict) -> dict[str, str]:
    """The few runner facts kept in each paper's trace, as short strings."""
    return {k: str(runner[k])[:200] for k in ("ollama_version", "gpu", "platform") if runner.get(k) is not None}


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=500)
    # Limit the question to some papers (paper IDs); default: every finished paper.
    paper_ids: list[str] | None = Field(default=None, max_length=50)


class InferenceImportRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    project_id: str=Field(min_length=1,max_length=200)
    package_id: str=Field(pattern=r"^rgpt_[a-f0-9]{24}$")
    result_archive_base64: str=Field(max_length=10_666_672)


@lru_cache(maxsize=1)
def shared_encoder():
    return BGEEncoder(device=os.getenv("RGPT_EMBEDDING_DEVICE", "cpu"),
                      local_only=os.getenv("RGPT_ALLOW_MODEL_DOWNLOAD", "0") != "1")


def llm_timeout() -> float:
    """Seconds to wait for one local extraction call (RGPT_LLM_TIMEOUT).

    The client defaults (120 s, 180 s for the bounded profile) were measured on
    a GPU. On CPU, Qwen 7B reading ~5.5k prompt tokens and writing up to 2,048
    takes far longer, and a timeout fails the paper even though Ollama keeps
    generating. The timeout does not change what is extracted."""
    value = float(os.getenv("RGPT_LLM_TIMEOUT", "1800"))
    if value <= 0:
        raise ValueError("RGPT_LLM_TIMEOUT must be positive")
    return value


def default_pipeline(req: ProcessRequest):
    provider = os.getenv("RGPT_LLM_PROVIDER", "ollama")
    if provider == "ollama":
        llm = local_client(req.generation_profile, model=os.getenv("RGPT_LLM_MODEL", "qwen2.5:7b"),
                          base_url=os.getenv("RGPT_OLLAMA_URL", "http://localhost:11434"), timeout=llm_timeout(),
                          keep_complete_fields=req.cut_off_output == "keep_complete_fields")
        if req.extraction_mode=="selection_v1":
            from pipeline.extraction.selection import schema
            llm.schema_factory=schema
    elif provider == "hosted":
        if req.extraction_mode!="quotation":
            raise ValueError("selection schema requires a supported structured-output client")
        if req.generation_profile != "default":
            raise ValueError("bounded profile requires local Ollama")
        llm = HostedClient(model=os.environ["RGPT_LLM_MODEL"], base_url=os.environ["RGPT_LLM_BASE_URL"])
    else:
        raise ValueError("unknown LLM provider")
    return EvidencePipeline(LiteratureSource(), ChromaIndex(req.project_id, encoder=shared_encoder()), llm,
                            retrieval=req.retrieval, context_mode=req.context_mode,
                            representation_profile=req.representation_profile,
                            extraction_mode=req.extraction_mode, field_set=req.field_set,
                            quote_matching=req.quote_matching,
                            context_builder={"revised": revised_context, "table_aware_v1": table_aware_context}.get(req.context_mode))


DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Vite dev server defaults. Override with RGPT_CORS_ORIGINS (comma-separated
# exact origins); set it to an empty string to disable CORS entirely.
DEFAULT_CORS_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


def cors_origins_from_env() -> list[str]:
    raw = os.environ.get("RGPT_CORS_ORIGINS")
    if raw is None:
        return list(DEFAULT_CORS_ORIGINS)
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    if "*" in origins:
        raise ValueError("RGPT_CORS_ORIGINS must list exact origins, not '*'")
    return origins


def create_app(pipeline_factory=default_pipeline,*,inference_input_root="data/inference-inputs",inference_result_root="data/inference-results",
               job_db: str | Path | None = None, max_active_jobs: int = 100,
               cors_origins: list[str] | None = None, paper_finder: BasePaperFinder | None = None,
               index_factory=None, chat_stream=None) -> FastAPI:
    paper_finder = paper_finder or BasePaperFinder()
    # Read access to a project's indexed chunks, for re-verification. The BGE
    # encoder is constructed lazily and never loaded just to read chunks.
    index_factory = index_factory or (lambda project_id: ChromaIndex(project_id, encoder=shared_encoder()))
    # Jobs persist in SQLite (RGPT_JOB_DB, default data/jobs.sqlite3); see api/jobs.py.
    job_store = JobStore(job_db or os.getenv("RGPT_JOB_DB", "data/jobs.sqlite3"), max_active=max_active_jobs)
    execution_lock = threading.Lock()
    worker: JobWorker | None = None

    @asynccontextmanager
    async def lifespan(app):
        # Resume jobs left QUEUED by a previous process; RUNNING ones are marked
        # interrupted when the store is first opened.
        if job_store.has_queued():
            worker.start()
        yield
        worker.stop()

    app = FastAPI(title="ResearchGPT V2", version="0.1.0", lifespan=lifespan)
    origins = cors_origins_from_env() if cors_origins is None else list(cors_origins)
    if origins:
        # No cookies or auth headers are used, so credentials stay disabled.
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False,
                           allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type"],
                           expose_headers=["Content-Disposition"])
    inference_store=TrustedInputStore(inference_input_root)

    @app.post("/api/inference/import",response_model=ExtractedPaper)
    def import_inference(req: InferenceImportRequest):
        try:trusted=inference_store.get(req.package_id)
        except FileNotFoundError:raise HTTPException(404,"registered inference input not found") from None
        except (PackageError,ValueError):raise HTTPException(422,"invalid registered inference input") from None
        import_id=uuid.uuid4().hex
        destination=Path(inference_result_root)/import_id
        try:
            raw=base64.b64decode(req.result_archive_base64,validate=True)
            unpack_result(raw,destination)
        except (ValueError,PackageError,binascii.Error,zipfile.BadZipFile):
            raise HTTPException(422,"invalid inference result archive") from None
        result=import_result(trusted,destination,output_root=destination/'local-verification')
        result.trace.update(import_id=import_id,project_id=req.project_id)
        return result

    @app.get("/health")
    @app.get("/api/health")
    def health():
        return {"status": "ok", "service": "researchgpt-v2", "port": 8000,
                "inference_readiness": "not_probed", "job_storage": "sqlite"}

    @app.post("/api/papers/discover", response_model=list[Paper])
    def discover(req: DiscoverRequest):
        if req.start_year > req.end_year:
            raise HTTPException(422, "start_year exceeds end_year")
        try:
            return LiteratureSource().discover(req.query, req.limit, (req.start_year, req.end_year))
        except Exception as exc:
            raise HTTPException(502, describe_discovery_error(exc)) from exc

    def validate_request(req):
        if (req.document_base64 is None) != (req.representation is None):
            raise HTTPException(422, "document_base64 and representation must be supplied together")
        if req.document_base64 is not None:
            try:
                data = base64.b64decode(req.document_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise HTTPException(422, "invalid base64 document") from exc
            if len(data) > 40_000_000:
                raise HTTPException(413, "document exceeds 40 MB")
            return data
        return None

    def execute(req, data, on_stage=None, remote=None):
        with execution_lock:
            document = from_bytes(req.paper, data, req.representation) if data is not None else None
            if document is not None and document.paper.acquisition_status == "FAILED":
                return ExtractedPaper(paper_id=req.paper.paper_id, acquisition_status="FAILED", status="ACQUISITION_FAILED",
                    errors=[{"stage": "acquisition", "code": "document_not_validated"}])
            try:
                pipeline = pipeline_factory(req)
            except Exception as exc:
                raise HTTPException(503, {"stage": "configuration", "code": type(exc).__name__}) from exc
            if req.extraction_runner == "kaggle":
                llm = getattr(pipeline, "llm", None)
                if not hasattr(llm, "transport"):
                    raise HTTPException(503, {"stage": "configuration", "code": "kaggle_needs_ollama_client"})
                # Without an imported answer the model call pauses the job; with
                # one, the answer is used only for the identical request.
                llm.transport = (replay_transport(remote["request_sha256"], remote["response"])
                                 if remote else deferred_transport)
                if remote and hasattr(pipeline, "reuse_index"):
                    pipeline.reuse_index = True    # indexed when the paper was prepared
            if on_stage is not None:
                try:
                    pipeline.on_stage = on_stage
                except AttributeError:  # a pipeline without progress reporting
                    pass
            if req.reask is not None:
                # Built on the paper's newest finished result at run time, so
                # re-asks queued one after another build on each other.
                entry = current_records(job_store.project_records(req.project_id)).get(req.paper.paper_id)
                base = entry["record"] if entry else None
                if base is None or base["status"] not in FINISHED or not base["result_json"]:
                    return ExtractedPaper(paper_id=req.paper.paper_id, acquisition_status=req.paper.acquisition_status,
                                          status="EXTRACTION_FAILED",
                                          errors=[{"stage": "reask", "code": "no_finished_result"}])
                previous = ExtractedPaper.model_validate_json(base["result_json"])
                return pipeline.reask(req.paper, previous, req.reask.fields, base["job_id"])
            return pipeline.run(req.paper, document)

    @app.post("/api/papers/process", response_model=ExtractedPaper)
    def process_paper(req: ProcessRequest):
        if req.extraction_runner != "local":
            raise HTTPException(422, "the Kaggle runner works through the job queue (POST /api/jobs)")
        return execute(req, validate_request(req))

    def work(request_json, data):
        req = ProcessRequest.model_validate_json(request_json)
        job_id = current_job_id()
        remote = None
        if req.extraction_runner == "kaggle" and job_id:
            saved = job_store.remote_response(job_id)
            remote = json.loads(saved) if saved else None
        try:
            result = execute(req, data, (lambda stage: job_store.set_stage(job_id, stage)) if job_id else None, remote)
        except RemoteModelPending as pending:
            raise WaitingForRemote(json.dumps({"request_sha256": pending.request_sha256,
                                               "request": pending.request})) from None
        if remote:
            result.trace["extraction_runner"] = {"runner": "kaggle", "request_sha256": remote["request_sha256"],
                                                 "model_seconds": remote.get("seconds"), **remote.get("runner", {})}
        status = "FAILED" if result.status.endswith("FAILED") else (
            "COMPLETE" if result.status == "COMPLETE" else "PARTIAL")
        return status, result, None

    worker = JobWorker(job_store, work)

    def enqueue(req: ProcessRequest) -> Job:
        data = validate_request(req)
        job = Job(job_id=uuid.uuid4().hex, project_id=req.project_id)
        # The document is stored once as bytes, not again inside the request JSON.
        stored = req.model_copy(update={"document_base64": None, "representation": req.representation})
        job_store.enqueue(job, stored.model_dump_json(), data)
        return job

    @app.post("/api/jobs", response_model=Job, status_code=202)
    def start_job(req: ProcessRequest):
        try:
            job = enqueue(req)
        except QueueFull:
            raise HTTPException(429, "job queue is full") from None
        worker.notify()
        return job

    @app.post("/api/projects/{project_id}/compare", response_model=CompareResponse, status_code=202)
    def compare(req: CompareRequest, project_id: str = FastAPIPath(min_length=1, max_length=200)):
        """Find relevance-ranked base papers for a topic and queue one comparison job each."""
        if req.start_year > req.end_year:
            raise HTTPException(422, "start_year exceeds end_year")
        try:
            papers = paper_finder.find(req.query, req.limit, (req.start_year, req.end_year), req.source)
        except Exception as exc:
            raise HTTPException(502, describe_discovery_error(exc)) from exc
        job_store.record_search(project_id, req.query, req.model_dump(exclude={"query"}))
        job_ids, not_queued = [], []
        for paper in papers:
            try:
                job_ids.append(enqueue(ProcessRequest(project_id=project_id, paper=paper, retrieval=req.retrieval,
                                                      generation_profile=req.generation_profile,
                                                      field_set="comparison_v1",
                                                      quote_matching="column_fit_v1",
                                                      cut_off_output="keep_complete_fields",
                                                      extraction_runner=req.extraction_runner)).job_id)
            except QueueFull:
                not_queued.append({"paper_id": paper.paper_id, "reason": "job queue is full"})
        if job_ids:
            worker.notify()
        return CompareResponse(project_id=project_id, query=req.query, selection_method=SELECTION_METHOD,
                               papers=papers, job_ids=job_ids, not_queued=not_queued)

    @app.get("/api/jobs", response_model=list[Job])
    def list_jobs(project_id: str | None = Query(default=None, max_length=200),
                  status: Literal["QUEUED", "RUNNING", "WAITING_KAGGLE", "COMPLETE", "PARTIAL", "FAILED"] | None = None,
                  limit: int = Query(default=50, ge=1, le=200)):
        # Newest first; results are omitted here. Fetch a single job for its result.
        return job_store.list(project_id=project_id, status=status, limit=limit)

    @app.post("/api/projects/{project_id}/cancel-queued", response_model=CancelResponse)
    def cancel_queued(project_id: str):
        # Queued papers become FAILED (cancelled_by_user); the running one finishes.
        return CancelResponse(project_id=project_id, cancelled=job_store.cancel_queued(project_id))

    @app.post("/api/projects/{project_id}/retry-failed", response_model=RetryResponse, status_code=202)
    def retry_failed(project_id: str, cancelled: bool = Query(
            default=False, description="Re-queue papers cancelled by the user instead of papers that failed")):
        """Queue again every paper whose newest job failed, with the same request.

        Papers the user cancelled are not failures and are left alone, unless
        cancelled=true, which re-queues only those. Earlier jobs stay as history;
        the review shows the newest job per paper."""
        latest = {paper_id: {**entry["record"], "request": ProcessRequest.model_validate_json(entry["record"]["request_json"])}
                  for paper_id, entry in current_records(job_store.project_records(project_id)).items()}
        response = RetryResponse(project_id=project_id, job_ids=[])
        for record in latest.values():
            if record["status"] != "FAILED" or (record["error"] == CANCELLED) != cancelled:
                continue
            if record["request"].representation is not None:
                response.skipped_uploads += 1
                continue
            request = record["request"]
            if request.field_set == "comparison_v1" and request.extraction_mode == "quotation":
                # Search-and-compare papers queued before cut_off_output existed
                # get today's compare setting; research (baseline) runs are unchanged.
                request = request.model_copy(update={"cut_off_output": "keep_complete_fields"})
            try:
                response.job_ids.append(enqueue(request).job_id)
            except QueueFull:
                response.not_queued += 1
        if response.job_ids:
            worker.notify()
        return response

    @app.post("/api/projects/{project_id}/reask", response_model=Job, status_code=202)
    def reask(project_id: str, body: ReaskRequest):
        """Queue a new model call for some unverified fields of one finished paper.

        The table keeps the current result until the re-ask finishes; a field is
        replaced only if its new answer verifies."""
        entry = current_records(job_store.project_records(project_id)).get(body.paper_id)
        if entry is None:
            raise HTTPException(404, "paper not in this project")
        record = entry["record"]
        if record["status"] not in FINISHED or not record["result_json"]:
            raise HTTPException(409, "the paper has no finished result to build on")
        if entry["reask"] is not None and entry["reask"]["status"] in UNFINISHED:
            raise HTTPException(409, "this paper is already being asked again")
        request = ProcessRequest.model_validate_json(record["request_json"])
        if request.extraction_mode != "quotation":
            raise HTTPException(409, "re-asking applies to quotation extraction only")
        result = ExtractedPaper.model_validate_json(record["result_json"])
        allowed = FIELD_SETS[request.field_set]
        if any(f not in allowed for f in body.fields) or len(set(body.fields)) != len(body.fields):
            raise HTTPException(422, "fields must be distinct fields of this paper's field set")
        done = [f for f in body.fields if any(v.final == "RETURNED" for v in result.fields.get(f, []))]
        if done:
            raise HTTPException(422, f"already verified: {', '.join(done)}")
        try:
            # A re-ask is one short model call, so it runs here even when the
            # paper's first answer came from Kaggle: a Kaggle round trip for one
            # column is not worth it. Its trace records the local runner.
            job = enqueue(request.model_copy(update={"reask": ReaskSpec(fields=body.fields),
                                                     "extraction_runner": "local"}))
        except QueueFull:
            raise HTTPException(429, "job queue is full") from None
        worker.notify()
        return job

    @app.post("/api/projects/{project_id}/reverify", response_model=ReverifyResponse)
    def reverify(project_id: str, body: ReverifyRequest | None = None):
        """Verify each paper's saved model answers again under a quote-matching
        rule, with no model call. Each re-verified paper becomes a new finished
        job (the earlier one stays as history) and the review shows the newest."""
        body = body or ReverifyRequest()
        latest = {paper_id: {**entry["record"], "request": ProcessRequest.model_validate_json(entry["record"]["request_json"])}
                  for paper_id, entry in current_records(job_store.project_records(project_id)).items()}
        out = ReverifyResponse(project_id=project_id, quote_matching=body.quote_matching,
                               reverified_job_ids=[], cells_before=0, cells_after=0)
        index = None
        for record in latest.values():
            request, paper_id = record["request"], record["request"].paper.paper_id
            if record["status"] not in ("COMPLETE", "PARTIAL") or not record["result_json"]:
                continue                                     # queued, running, failed: nothing to verify
            result = ExtractedPaper.model_validate_json(record["result_json"])
            saved = result.trace.get("verification_input")
            if request.extraction_mode != "quotation":
                out.skipped.append({"paper_id": paper_id, "reason": "selection_mode"})
                continue
            if not saved:
                out.needs_rerun += 1
                if body.rerun_legacy:
                    try:
                        out.rerun_job_ids.append(enqueue(request.model_copy(
                            update={"quote_matching": body.quote_matching, "reask": None})).job_id)
                    except QueueFull:
                        out.skipped.append({"paper_id": paper_id, "reason": "queue_full"})
                continue
            if request.quote_matching == body.quote_matching:
                out.unchanged += 1
                continue
            index = index or index_factory(project_id)
            corpus = index.all_chunks(paper_id)
            if corpus_digest(corpus) != result.trace.get("chunk_corpus_sha256"):
                out.skipped.append({"paper_id": paper_id, "reason": "indexed_text_changed"})
                continue
            # The verifier reads only the paper id and its acquisition status.
            paper = request.paper.model_copy(update={"acquisition_status": result.acquisition_status})
            fields = verify_saved(saved, list(result.fields), paper, corpus, body.quote_matching)
            count = lambda fs: sum(v.final == "RETURNED" for vs in fs.values() for v in vs)
            out.cells_before += count(result.fields)
            out.cells_after += count(fields)
            trace = {**result.trace, "quote_matching": body.quote_matching,
                     "reverified_from": {"job_id": record["job_id"], "quote_matching": request.quote_matching}}
            new = result.model_copy(update={"fields": fields, "status": result_status(fields), "trace": trace})
            job = Job(job_id=uuid.uuid4().hex, project_id=project_id)
            new_request = request.model_copy(update={"quote_matching": body.quote_matching, "reask": None})
            status = "COMPLETE" if new.status == "COMPLETE" else "PARTIAL"
            job_store.record_finished(job, new_request.model_dump_json(), status, new)
            out.reverified_job_ids.append(job.job_id)
        if out.rerun_job_ids:
            worker.notify()
        return out

    @app.get("/api/projects/{project_id}/kaggle/batch",
             responses={200: {"content": {"application/json": {}}}})
    def kaggle_batch(project_id: str):
        """The model requests of a project's papers waiting for Kaggle, as one
        file for the Kaggle notebook. Downloading it changes nothing."""
        waiting = job_store.waiting_requests(project_id)
        if not waiting:
            raise HTTPException(404, "no papers in this project are waiting for Kaggle")
        items = []
        for row in waiting:
            saved = json.loads(row["remote_request"])
            items.append({"job_id": row["job_id"], "request_sha256": saved["request_sha256"],
                          "request": saved["request"]})
        body = {"format": KAGGLE_BATCH_FORMAT, "project_id": project_id,
                "created_at": datetime.now(timezone.utc).isoformat(), "items": items}
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", project_id).strip("-") or "project"
        return Response(json.dumps(body, ensure_ascii=False), media_type="application/json", headers={
            "Content-Disposition": f'attachment; filename="rgpt-kaggle-batch-{name}.json"'})

    @app.post("/api/projects/{project_id}/kaggle/results", response_model=KaggleImportResponse, status_code=202)
    def kaggle_results(project_id: str, body: KaggleResults):
        """Import the Kaggle notebook's answers. Each answered paper is queued to
        run again here with its answer, which is used only if the paper's model
        request is unchanged; quotes are verified here as usual."""
        if body.project_id != project_id:
            raise HTTPException(422, f"these results belong to project {body.project_id!r}")
        waiting = {row["job_id"]: json.loads(row["remote_request"])["request_sha256"]
                   for row in job_store.waiting_requests(project_id)}
        runner = _runner_info(body.runner)
        out = KaggleImportResponse(project_id=project_id, imported=[])
        for answer in body.results:
            skip = lambda reason: out.skipped.append({"job_id": answer.job_id, "reason": reason})
            if answer.job_id not in waiting:
                skip("not_waiting")                 # already imported, cancelled or another project's
            elif waiting[answer.job_id] != answer.request_sha256:
                skip("request_mismatch")
            elif answer.error or answer.response is None:
                skip("kaggle_error")                # stays waiting; run the notebook again
            elif (not isinstance((answer.response.get("message") or {}).get("content"), str)
                  or answer.response.get("done") is not True):
                skip("invalid_response")
            elif job_store.resume_with_remote(answer.job_id, project_id, json.dumps(
                    {"request_sha256": answer.request_sha256, "response": answer.response,
                     "seconds": answer.seconds, "runner": runner})):
                out.imported.append(answer.job_id)
            else:
                skip("not_waiting")
        if out.imported:
            worker.notify()
        return out

    def default_chat_stream(system: str, user: str):
        return ollama_chat_stream(system, user, base_url=os.getenv("RGPT_OLLAMA_URL", "http://localhost:11434"),
                                  model=os.getenv("RGPT_LLM_MODEL", "qwen2.5:7b"), timeout=llm_timeout())

    @app.post("/api/projects/{project_id}/ask",
              responses={200: {"description": "Newline-delimited JSON events: status, passages, token..., then "
                                              "done (answer and checked citations) or error",
                               "content": {"application/x-ndjson": {}}}})
    def ask(project_id: str, body: AskRequest):
        """Answer a question from the project's finished papers. Qwen must quote
        passages as "exact words" [n]; each quote is checked word for word."""
        records = job_store.project_records(project_id)
        if not records:
            raise HTTPException(404, "project has no jobs")
        review = build_review(project_id, records)
        papers = [{"paper_id": p.paper.paper_id, "ref": p.ref, "title": p.paper.title or p.paper.paper_id}
                  for p in review.papers if p.job_status in FINISHED]
        if body.paper_ids:
            papers = [p for p in papers if p["paper_id"] in set(body.paper_ids)]
        if not papers:
            raise HTTPException(409, "no finished papers to ask about yet")
        stream = chat_stream or default_chat_stream

        def lines():
            yield json.dumps({"type": "status", "text": f"Finding passages in {len(papers)} paper(s)"}) + "\n"
            try:
                passages = select_passages(index_factory(project_id), papers, body.question.strip())
            except Exception as exc:
                yield json.dumps({"type": "error", "message": f"passage search failed ({type(exc).__name__})"}) + "\n"
                return
            for event in answer_events(body.question.strip(), passages, stream):
                yield json.dumps(event, ensure_ascii=False) + "\n"

        # X-Accel-Buffering: nginx passes each line on as soon as it is written.
        return StreamingResponse(lines(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.delete("/api/projects/{project_id}", response_model=DeleteProjectResponse)
    def delete_project(project_id: str):
        """Permanently delete a project: its jobs, results, saved searches and
        search index. Refused (409) while one of its papers is running."""
        try:
            counts = job_store.delete_project(project_id)
        except ProjectBusy:
            raise HTTPException(409, "a paper in this project is running; wait for it to finish, then delete") from None
        if counts is None:
            raise HTTPException(404, "project has no jobs")
        try:
            index_factory(project_id).drop()
            index_deleted = True
        except Exception:  # the jobs are gone either way; report the index separately
            index_deleted = False
        return DeleteProjectResponse(project_id=project_id, jobs_deleted=counts["jobs"],
                                     searches_deleted=counts["searches"], index_deleted=index_deleted)

    @app.get("/api/projects", response_model=list[ProjectSummary])
    def list_projects(limit: int = Query(default=100, ge=1, le=200)):
        # Projects exist implicitly: one per project_id that has at least one job.
        return job_store.projects(limit)

    def project_review(project_id: str) -> Review:
        records = job_store.project_records(project_id)
        if not records:
            raise HTTPException(404, "project has no jobs")
        search = job_store.latest_search(project_id)
        return build_review(project_id, records, topic=search["query"] if search else None)

    @app.get("/api/projects/{project_id}/review", response_model=Review)
    def get_review(project_id: str):
        return project_review(project_id)

    @app.get("/api/projects/{project_id}/review/download",
             responses={200: {"content": {"text/markdown": {}, DOCX_MEDIA_TYPE: {}}}})
    def download_review(project_id: str, format: Literal["md", "docx"] = "docx"):
        review = project_review(project_id)
        if format == "md":
            body, media = render_markdown(review).encode("utf-8"), "text/markdown; charset=utf-8"
        else:
            body, media = render_docx(review), DOCX_MEDIA_TYPE
        return Response(body, media_type=media, headers={
            "Content-Disposition": f'attachment; filename="{download_name(project_id, format)}"'})

    @app.get("/api/jobs/{job_id}", response_model=Job)
    def get_job(job_id: str):
        job = job_store.get(job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        return job

    return app


app = create_app()
