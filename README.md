# ResearchGPT V2

A single FastAPI backend integrating the audited research acquisition, structural parsing, provenance chunking and abstaining evidence gate with shared contracts, isolated Chroma collections and optional hybrid retrieval.

**Development review checkpoint, 2026-11-15.** The saved local checkpoint reports **173 tests passing**, with 0 failures/skips and one dependency warning. A separate offline publication check passed 30 packaging/import regression cases. Clean Kaggle end-to-end inference, independent scientific validation and production readiness remain pending. Review scope, executed checks and remaining tasks are recorded in [the teammate review status](research/reports/REVIEW_STATUS.md).

The retained second Kaggle run generated 349 tokens/EOS and failed schema validation with 12 violations across 10 fields. The schema-constrained adapter, v4 ZIP/bin staging, cu130 dependency overlay and preflight diagnostics have local regression coverage. The source-backed 41.8 tuple remains `needs_human_review`. The committed notebooks are experimental templates. Later experimental/audited notebook changes require repository review and tests before integration, followed by clean Kaggle validation. See the [saved recovery report](research/reports/KAGGLE_RECOVERY_REPORT.md), [recovery cells](research/reports/KAGGLE_RECOVERY_CELLS.md), [private setup](research/kaggle/INFERENCE.md) and [teammate contract](docs/RETRIEVAL_INTEGRATION.md).

Read [progress](docs/PROGRESS.md), [audit](research/reports/INTEGRATION_AUDIT.md), [blockers](docs/BLOCKERS.md), [diagnostics](research/reports/DIAGNOSTIC_TRACE.md) and [evaluation](research/reports/EVALUATION.md). Source attribution and exact hashes are in [SOURCE_MANIFEST.json](docs/SOURCE_MANIFEST.json).

Layout: the service is in `api/`, `pipeline/`, `shared/` and `src/`, with tests in `tests/` and current documentation in `docs/`. Experiments, Kaggle runners, scripts, reports and saved evidence are in [`research/`](research/README.md).

## Setup

Python 3.10+; select a compatible PyTorch build for your hardware first. Use a clean environment to avoid the native-library conflict recorded above.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e '.[retrieval,hybrid,test]'
```

`requirements-tested.txt` records directly tested dependency versions, not a complete transitive lock or proof of clean-environment reproduction. This session reused existing system packages plus a local rank-bm25 install. No global upgrades were made.

BGE-M3 uses `BAAI/bge-m3` revision `5617a9f61b028005a4858fdac845db406aefb181`, max length 1024, normalized vectors. Cached weights are used by default. Set `RGPT_ALLOW_MODEL_DOWNLOAD=1` only when you intend to download missing weights. Local inference defaults to existing Ollama `qwen2.5:7b`, context 8192, output cap 768. No weights or indexes belong in Git.

```powershell
.venv\Scripts\python.exe -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

`GET /health` reports server liveness and explicitly does not assert inference readiness. Interactive API docs are at `http://127.0.0.1:8000/docs`.

## API

- `POST /api/papers/discover`: query, limit, start_year, end_year; audited Semantic Scholar discovery. S2 may rate-limit; optional `S2_API_KEY` is read from the environment.
- `POST /api/papers/process`: project_id, paper, retrieval (`five_query` default, `table_aware_v1`, `hybrid` or opt-in `hybrid_v2`), context_mode (`current` default or `revised`). Omit document fields for fallback acquisition, or provide document_base64 plus representation (`pdf` or `jats_xml`). Uploads must pass identity and content checks.
- `POST /api/jobs`: same request, returns job_id with HTTP 202. `GET /api/jobs/{job_id}` polls status/result/error. `GET /api/jobs` lists jobs newest first, filtered by `project_id` and `status`, with `limit` from 1 to 200 (default 50). The list omits results, so fetch a single job to get its result. Jobs are stored in SQLite at `RGPT_JOB_DB` (default `data/jobs.sqlite3`) and survive restarts. QUEUED jobs resume after a restart. A job that was RUNNING when the server stopped becomes FAILED with error `interrupted_by_restart` and is not re-run automatically. One worker thread runs jobs one at a time, so model and index work stays serialized. At most 100 jobs can be QUEUED or RUNNING at once; more requests get HTTP 429. Run one API process per job database.
- `POST /api/projects/{project_id}/compare`: one-click topic comparison. Body: query, limit (1-20, default 10), start_year, end_year, retrieval, generation_profile (default `bounded`). It fetches a Semantic Scholar pool of max(25, 5 x limit), at most 100. It ranks abstracts by BGE-M3 similarity to the topic, shortlists the 2 x limit most relevant, and puts likely open full text first (open-access PDF, arXiv or PMC ID). It then queues one job per selected paper with `field_set: comparison_v1` and returns the papers (each with a `selection` record) and job IDs. Discovery errors return 502.
- `field_set` on process and job requests: `baseline` (default; the audited 10 fields and an unchanged prompt) or `comparison_v1`, which adds `features` (the paper's focus and contributions). `comparison_v1` requires `quotation` extraction and has not been evaluated against the baseline.
- `GET /api/projects`: one summary per project (job counts by status, last submission), most recent first. A project exists once it has a job.
- `GET /api/projects/{project_id}/review`: the comparison table, with the project topic (from the latest compare) and the 9 agreed columns. The columns are journal details (DOI, year, citation), problem statement, objective, research gap, methodology (method plus datasets), features (focused), results and discussion (results, metrics and key findings), limitations and future scope. There is one row per paper, from the newest job for each paper ID, with raw fields and a per-column `cell_states` (`verified`, `no_evidence`, `not_in_field_set`, `not_extracted` or `pending`). Returns 404 if the project has no jobs.
- `GET /api/projects/{project_id}/review/download?format=docx|md`: a downloadable review document (Word by default, or Markdown). It is assembled from stored results only, with no model call. It contains the comparison table (landscape in Word), each column's verified verbatim quotations with page and section, and a reference list. Every non-quoted cell states why it is empty.

Example acquisition request body:

```json
{"project_id":"demo","paper":{"paper_id":"arxiv:1706.03762","title":"Attention Is All You Need","externalIds":{"ArXiv":"1706.03762"}},"retrieval":"five_query","context_mode":"current"}
```

Output uses `ExtractedPaper.fields`: original field names plus objective/future_scope. Each value has explicit RETURNED/ABSTAINED final state, status, evidence_span and source_refs. **Only RETURNED values are findings**. Missing full text, failed model calls and unsupported evidence are distinct statuses. Strict numerical verification requires a complete subject/dataset/metric/value relationship and unambiguous experimental scope. Source quotations are deliberately conservative.

Hosted compatible chat endpoints are supported by setting `RGPT_LLM_PROVIDER=hosted`, `RGPT_LLM_BASE_URL`, `RGPT_LLM_MODEL`, and `LLM_API_KEY`. Hosted transport is unit-tested with mocks; no paid/hosted request was executed. Other settings: `RGPT_OLLAMA_URL`, `RGPT_EMBEDDING_DEVICE` (cpu default), `RGPT_LLM_TIMEOUT` (seconds per local extraction call, default 1800 so CPU-only runs do not time out), `OPENALEX_API_KEY` (optional, paper search). Secrets never belong in config commits.

The frontend is a separate React + TypeScript + Vite app that calls this API over HTTP. CORS allows the Vite dev server (`http://localhost:5173` and `http://127.0.0.1:5173`) by default. Set `RGPT_CORS_ORIGINS` to a comma-separated list of exact origins to change it, or to an empty string to disable CORS. `*` is rejected. Credentials are not allowed, and only GET/POST with a `Content-Type` header are permitted. The OpenAPI schema at `/openapi.json` is the contract for generating frontend types. The starter app is in `frontend/`; see `frontend/README.md`.

## Docker

`compose.yaml` runs the API and the web app; Qwen stays in Ollama.

```bash
ollama pull qwen2.5:7b          # once, on this computer
docker-compose up --build -d    # or: docker compose up --build -d
# open http://localhost:8080
```

- `frontend`: the Vite build served by nginx on port `RGPT_WEB_PORT` (default
  8080). nginx proxies `/api` and `/health` to the backend, so there is one
  origin and no CORS.
- `backend`: FastAPI on CPU, not published to the host. Jobs and the Chroma
  index are kept in the `rgpt-data` volume, separate from a local dev
  backend's `./data` (two backends must never share one job database).
- BGE-M3 is not downloaded in the container: the host's Hugging Face cache
  (`HF_CACHE_DIR`, default `~/.cache/huggingface`) is mounted read-only and
  must already hold `BAAI/bge-m3` (and `BAAI/bge-reranker-v2-m3` for the
  optional `sections_rerank_v1` retrieval).
- Ollama: by default the host's (`host.docker.internal:11434`). To run it in a
  container: `RGPT_OLLAMA_URL=http://ollama:11434 docker-compose --profile ollama up --build -d`,
  then `docker-compose exec ollama ollama pull qwen2.5:7b` (about 4.7 GB).
- Passed through when set: `OPENALEX_API_KEY`, `RGPT_LLM_MODEL`,
  `RGPT_LLM_TIMEOUT`.

## Free GPU on Kaggle

Choose **Run Qwen on: Kaggle GPU** in Search and compare. Papers are prepared
on this computer and wait; the Progress tab downloads one batch file, the
notebook `deploy/kaggle/ollama_batch.ipynb` answers it on Kaggle's GPU, and
the results file is imported back and verified here. See
[docs/KAGGLE.md](docs/KAGGLE.md).

## Verification

The six-paper runner uses the predecessor's ordered Level 2 selection in
`research/configs/six_paper_level2.json`. It acquires current sources, checkpoints each
paper and writes the six V2 records under `outputs/six-paper/<run-id>/`.
The matching index lives under `data/six-paper/<run-id>/chroma/`.
Use the existing `.venv-gpu`, cached BGE-M3 and local Ollama model.

```powershell
& '.\.venv-gpu\Scripts\python.exe' -X utf8 -B -m research.scripts.six_paper --run-id my-level2-run --device cuda
& '.\.venv-gpu\Scripts\python.exe' -X utf8 -B -m research.scripts.six_paper --run-id my-level2-run --device cuda --verify
```

For an interrupted run, repeat the first command with `--resume` and the same
run ID and device. See `manifest.json` for source versions when available,
hashes, stage outcomes and the results of reopening and querying the index.

```powershell
.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider tests -q --junitxml=outputs/pytest.xml
.venv\Scripts\python.exe -B -m research.scripts.record_tests outputs/pytest.xml
.venv\Scripts\python.exe -B -m research.scripts.evaluate --output outputs/fixture_evaluation.json
```

Tests include real generated-PDF parsing, synthetic JATS/LaTeX, real Chroma/BM25 and explicitly recorded encoder/model/reranker doubles. Windows managed sandbox permissions may require test execution outside the sandbox; see TESTING.md. The four-arm harness uses frozen synthetic annotations and deterministic candidate replay, **not real dense/model accuracy**. It marks missing hybrid dependencies unavailable rather than substituting another configuration.

Optional bounded live checks (network/model required):

```powershell
.venv\Scripts\python.exe -B -m research.scripts.smoke_live
.venv\Scripts\python.exe -B -m research.scripts.smoke_live --model
.venv\Scripts\python.exe -B -m research.scripts.smoke_llm --name local_fixture_check
```

Generated documents, indexes and raw outputs stay in ignored `data/` or `outputs/`. Do not rerun the original 60-paper experiment without approval. No frontend, authentication, Docker, deployment, synthesis/export system or entire teammate app was migrated.
