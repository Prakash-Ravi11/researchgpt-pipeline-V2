# Progress

### Ask the papers: JSON answers with a quote per point - 2026-12-28

On the user's 10-paper project (dsdsd) the free-text chat answered
"Which metrics are used to evaluate the retrieval component?" with one vague
sentence and no quotation marks (0 quotes checked), although the passages named
the metrics. A stricter free-text prompt plus checking of unquoted "(Pn)"
citations still gave 0 of 8 verified on 3 questions: Qwen 2.5 7B paraphrased or
put quotes in parentheses.

Change (`pipeline/chat.py`, `AskPanel.tsx`): Qwen answers with Ollama structured
output, `{"points": [{"passage", "quote", "point"}]}`. Each quote is checked in
its passage, or accepted in exactly one other passage and marked relocated (as
in table verification). Passages are shown to the model with line breaks as
spaces, so "compara- tive" is accepted as a line-break hyphen. The panel shows
each point as soon as it is complete while Qwen writes, then every point with
its quote and a check mark or cross. A non-JSON answer ends with an error event;
an empty list says the passages do not answer.

Validation (live, real Qwen on CPU through the user's backend, project dsdsd):
- Same 3 questions: 7 of 8 quotes verified (2 of them relocated), 69-126 s
  each; answers name NQ/FEVER/WoW, the MIRAGE benchmark, MAP/Recall/nDCG.
- The 1 failure was "compara- tive"; with the line-break fix that exact quote
  now resolves against the stored passage (not re-run through Qwen).
- tests/test_paper_chat.py (4 tests, scripted model): checking, relocation,
  ambiguity, repeated quotes, JSON parsing, the streamed endpoint, non-JSON.
  Full suite 281 passed. Frontend lint and build OK.

### Second Kaggle batch imported; Ask Qwen again always runs locally - 2026-12-28

After the exact-search fix the 2 refused papers were retried (prepared again)
and a 4-paper batch ran on Kaggle (Tesla T4, 55-205 s per paper; Ragas hit
the length limit). Before the run, all 4 saved requests were rebuilt offline
from a copy of the data and matched their SHA-256. Import: all 4 PARTIAL, no
errors. Verified columns: Ragas 7/11, arxiv:2411.09213 5/11, arxiv:2405.07437
4/11, arxiv:2509.03787 1/11.

Found: Ask Qwen again copied the paper's request, including
`extraction_runner: kaggle`, so a one-column re-ask waited for a Kaggle batch.
Change: the re-ask endpoint queues it with `extraction_runner: local`.
tests/test_kaggle_offload.py: after an import, a re-ask no longer waits for
Kaggle (fails on the old code, passes now). Full suite 280 passed.

### Exact per-paper dense search (fixes Kaggle answers refused on import) - 2026-12-27

Branch `feat/exact-paper-search` from `feat/paper-chat` (stacked like the
earlier items). First real Kaggle run (project dsdsd, 10 papers, Tesla T4,
50-197 s per paper): the results file held 8 answers (the last 2 papers had
none and stay WAITING_KAGGLE, as designed); 6 imported (PARTIAL), 2 were
refused with RemoteRequestChanged.

Cause: `ChromaIndex.search` used Chroma's approximate HNSW query with a
paper filter. Its results depend on the other papers in the collection, so a
paper prepared early rebuilt a different passage set after later papers were
indexed. Rebuilt offline from a copy of the data: eRAG's request matched its
saved SHA-256 exactly; the survey (arxiv:2405.07437) lost one passage
("Consistency", chunk 77). On the current collection, 2 of 5 searches for
arxiv:2509.03787 (990 chunks) differed from exact search.

Change: `search` scores all of the paper's stored vectors exactly (cosine,
float64, ties by chunk id); trace strategy `dense_cosine_exact`. Retrieval no
longer depends on what else is in the project. Kaggle batch and results files
are git-ignored (they hold paper text).

Validation:
- tests/test_exact_paper_search.py (fixture hash vectors, 256 dimensions,
  1,000 chunks): exact order, unchanged after adding three papers. Fails on
  the old code (wrong passage at rank 7), passes now.
- tests/test_sections_retrieval.py: the Results column's first pick is now
  asserted to be under "3.2 Main Findings" (P:10 or P:11), not P:10 exactly;
  the 3-dimensional test encoder gives most passages equal scores, so which
  column takes P:10 depends on tie order.
- Full suite 280 passed (111 s). One earlier run under load had 1 failure that
  was not captured; the known flaky test_six_paper is the likely one.
- Fixture evaluation: no scored difference.
- Not yet re-run: the 2 refused papers. They need preparing again with this
  code (their saved requests came from the approximate search) and a new
  Kaggle batch.


### Ask the papers: chat answers with checked quotes - 2026-12-27

Branch `feat/paper-chat` from `feat/column-fit` (user-approved). New tab "Ask
the papers": a question about a project's finished papers is answered by
Qwen (local Ollama) from retrieved passages, streamed as it is written.

Change: `pipeline/chat.py` picks passages (BM25 + dense search over the
project index, up to 4 per paper and 8 in all, bibliography and
acknowledgments excluded), labels them P1, P2, ... (papers use [n] for their
own references) and asks Qwen to quote exact words as `"words" (P2)`. When
the answer is done, each quote is looked up in its own passage with the same
matcher as table verification; the UI marks each one verified or not, with
the reason. `POST /api/projects/{id}/ask` streams NDJSON events (status,
passages, token, done or error); 404 for an unknown project, 409 when no
paper has finished. Frontend: `AskPanel.tsx`, turns kept per project,
passages collapsible. No change to the table pipeline.

Validation:
- tests/test_paper_chat.py (3 tests, fixture document, scripted model
  stream): citation checking (right passage, wrong passage, missing passage,
  paper reference numbers ignored), the streamed endpoint end to end, 404/409.
- Live, real Qwen 2.5 7B on CPU, real paper (kaggle-e2e scratch project):
  the first prompt ([n] labels) gave answers citing the paper's own
  references with no quotes (cited 0). After P labels and a worked example:
  "Which metrics are used to evaluate the retrieval component..." cited 1,
  verified 1 (40.6 s); "What limitations or open challenges..." cited 1,
  verified 1 (18.3 s). Answers are short (one quoted sentence each).
- Docker: `docker-compose build` and `up -d` with this branch; backend
  healthy. Through nginx on :8080 (project sfsf, 10 papers, host Ollama):
  "What evaluation metrics do these papers use?" streamed (passages at 50 s,
  done at 115 s); cited 1, verified 0, and the rejection was correct: Qwen
  joined two non-adjacent sentences and reworded the second.
- Full suite 279 passed. Fixture evaluation: no scored difference. Frontend
  lint, typecheck and build OK; OpenAPI and types regenerated.
- Limits: three live questions; Qwen 7B sometimes misquotes (caught and shown
  as not verified); quotes are checked, the prose
  around them is not; on CPU the first token takes 10 to 45 s.


### column_fit_v1: withhold real quotes that do not answer their column - 2026-12-27

Branch `feat/column-fit` from `feat/reranker` (user-approved). Verification
proves a quote is word for word in the paper, not that it answers its column
(e.g. "Results in Table 4 reveal three key findings." as Metrics).

Change: `pipeline/evidence/fit.py` cue lists for metrics, datasets, results,
key_findings, limitations and future_scope; open columns (objective, method,
features, problem statement, research gap) are not checked. New rule set
`column_fit_v1` = quote_relocation_v1 + the fit check (last step of
verification; reason `off_topic_for_field`, explained in the drawer). No
model call, so Re-verify applies it to saved answers. Search and compare and
the Re-verify button now use column_fit_v1 (ReverifyRequest default too);
strict_v1 stays the research baseline.

Validation:
- Replay on every VERIFIED cell of the newest run per paper in the local dev
  database, the Docker database (sfsf), the reference-paper copy and the
  Kaggle end-to-end copy (replay_fit.py, no model call): first cue lists
  withheld 5 of 31 checked cells; 4 were right (a code-release sentence and
  two non-future sentences as Future scope, a garbled table header as
  Datasets), 1 wrong (a Limitations sentence with "unsuitable"). After adding
  unsuitable/need to/lack: 4 of 31 withheld, all four judged right.
- tests/test_quote_matching.py: verifier-level check on the eRAG code-release
  sentence, cue checks per column. Re-verify and compare tests updated to the
  new rule. Full suite 276 passed. Fixture evaluation: no scored difference.
  Frontend lint, typecheck and build OK; OpenAPI and types regenerated.
- Limits: cue lists are English keyword rules, judged on 31 cells from a few
  papers; a model-based judge was not used (minutes per cell on CPU).

### sections_rerank_v1 (bge-reranker-v2-m3) and acknowledgments filter - 2026-12-27

Branch `feat/reranker` from `feat/section-chunks` (user-approved, as was the
download). Model: BAAI/bge-reranker-v2-m3 at revision 953dc6f6f85a1b2d...,
2.27 GB, in the Hugging Face cache (Windows refused the cache's symlinks for
two small tokenizer files; they were copied from the cache's own blobs after
matching the blob IDs Hugging Face publishes for that revision).

Change (opt-in retrieval mode `sections_rerank_v1`; other modes unchanged):
- `pipeline/retrieval/rerank.py`: CrossEncoderReranker, lazy, local files only
  unless RGPT_ALLOW_MODEL_DOWNLOAD=1, released after each paper's retrieval
  (memory free before Ollama loads Qwen).
- `SectionsRerankRetriever`: sections_v1 with each column's candidates
  re-sorted by the cross-encoder for that column's query, +0.5 to the score
  in a preferred section; `trace.retrieval_rerank` keeps the top 5 per column.
- sections_v1 (both modes) now leaves out passages under a re-read
  Acknowledgments heading: on eRAG, Future scope had picked "This work was
  supported in part by ...". hybrid_v2 never sees that label.

Validation:
- tests/test_sections_retrieval.py 3 (keyword reranker double; reranker
  released once). Full suite 275 passed. Fixture evaluation: no scored
  difference from the committed baseline.
- Real model, retrieval only, CPU, the two reference papers (cmp_rerank.py):
  reranking takes 199.6 s (Ragas) and 241.4 s (eRAG) vs 13.0 s and 1.4 s
  for sections_v1. First picks differ for some columns, mixed: Metrics better
  on both (a metric definition; the Table 1 caption), eRAG Results worse
  (picks the research question). Not worth ~4 CPU minutes per paper as a
  default; sections_v1 is the recommended mode. Not yet measured with Qwen.

### sections_v1 retrieval: one search per column, sections re-read - 2026-12-27

Branch `feat/section-chunks` from `feat/kaggle-offload` (user-approved). The
parser's section labels key on heading words and miss numbered headings that
PDF extraction leaves as short paragraphs: in Ragas 32 of 42 passages that
hybrid_v2 delivered were labelled "abstract" and 9 carried reference-entry
labels ("2019. latent retrieval ..."); in eRAG 23 of 28 were
"experimental_setup" and none "results".

Change (opt-in retrieval mode `sections_v1`; parser, stored chunks, chunk IDs
and every other mode unchanged):
- `infer_sections(chunks)`: re-reads standalone heading lines in source order
  ("3.2 Main Findings", "IV. RESULTS", "References", appendix "A ..."; at most
  two digits, so a year never starts a heading). Used only as a retrieval
  preference and recorded in `trace.retrieval_sections`.
- `SectionsRetriever` (subclass of hybrid_v2): the bibliography filter uses the
  re-read labels; one BM25 + dense RRF list per column (FIELD_QUERIES, now
  shared with Ask Qwen again), scores x1.5 in the column's preferred sections
  (FIELD_SECTIONS); columns take turns filling the 50-passage selection; table
  expansion as hybrid_v2; `trace.retrieval_fields` says which column picked
  each passage. Optional cross-encoder hook per column (for the reranker step).
- `hybrid_v2` behaviour unchanged (its filter takes an optional section).
- Frontend: sections_v1 in the retrieval list; OpenAPI and types regenerated.

Validation:
- tests/test_sections_retrieval.py (2, synthetic chunks, test encoder).
  Full suite 274 passed. Frontend lint clean, typecheck and build OK.
- Fixture evaluation: every scored value identical to
  research/evidence/fixture_evaluation.json (only latency and memory differ).
- Retrieval only, no model call, on the two reference papers (scratch copy of
  their index; script cmp_sections.py), at the 2,500-word context:
  Ragas: delivered 48 (hybrid_v2 42); excluded 37 (23), no reference entries
  delivered (hybrid_v2: 9). eRAG: delivered 26 (28); re-read sections of
  delivered passages abstract 4, introduction 4, method 1, setup 7, results 8,
  conclusion 1, acknowledgments 1 (hybrid_v2: setup 23, abstract 5 by parser
  label). Every passage cited by an earlier VERIFIED value of these papers is
  delivered by both modes (that set is biased toward what earlier runs saw).
- Not yet measured with Qwen: whether more cells verify. Needs a model run.

### Kaggle runner: reuse the saved index on import - 2026-12-26

An imported paper runs again locally (the request check needs it), and that
re-embedded the whole paper although it was indexed when prepared. Now
`EvidencePipeline.reuse_index` (opt-in, set only for a run with an imported
Kaggle answer) skips `replace_paper` when the index already holds exactly the
same chunks (corpus SHA-256 of `all_chunks` equals the parsed chunks);
otherwise it re-indexes as before. `trace.index_reused` records it.

Validation: tests/test_kaggle_offload.py now 7 (index written once across
prepare and import; reuse only when the stored chunks match, rebuilt after
they change). Full suite 272 passed. Real paper (scratch copy, replayed
answer, no model call): 36.2 s with reuse (indexing 0.2 s, retrieval 28.3 s
incl. BGE-M3 load) vs 190.9 s rebuilding (indexing 183.5 s); both PARTIAL.

### Run Qwen on a free Kaggle GPU (opt-in Kaggle runner) - 2026-12-26

Branch `feat/kaggle-offload`, created from `deploy/docker` with the user's
approval. The laptop has no NVIDIA GPU (i7-1360P, 16 GB, Iris Xe; Ollama
reports size_vram 0), so Qwen takes about 15 min per paper. The user chose
the free option, Kaggle, as a batch export and import (no tunnel to Kaggle).

Change (local runs unchanged; `extraction_runner` defaults to `local`):
- `pipeline/extraction/remote.py`: `request_digest` (SHA-256 of canonical
  JSON), `RemoteModelPending` (a BaseException, so the pipeline and re-ask
  do not turn the pause into a failure), `deferred_transport`,
  `replay_transport` (raises `RemoteRequestChanged` unless the rebuilt
  request is identical). `OllamaClient(transport=...)` replaces the HTTP call.
- Jobs: new status `WAITING_KAGGLE`, columns `remote_request` and
  `remote_response`; the worker parks a job on `WaitingForRemote`.
  Waiting jobs survive restarts, count in `ProjectSummary.waiting`, and
  "cancel queued" cancels them too.
- API: `extraction_runner` on ProcessRequest and CompareRequest;
  `GET /api/projects/{id}/kaggle/batch` (one JSON file),
  `POST /api/projects/{id}/kaggle/results` (checks project, waiting job and
  request SHA-256; failed or unfinished answers leave the paper waiting).
  Imported papers run again locally with the answer and are verified as
  usual; `trace.extraction_runner` records the runner, request SHA-256,
  Ollama version, GPU and model seconds. `/api/papers/process` refuses the
  Kaggle runner (422).
- `deploy/kaggle/run_batch.py` (stdlib only) and the generated notebook
  `deploy/kaggle/ollama_batch.ipynb` (`python -m deploy.kaggle.build_notebook`):
  installs Ollama 0.40.22, sends each saved request unchanged, rewrites the
  results file after every paper, skips answered papers when run again,
  warns if the model runs on the CPU.
- Frontend: "Run Qwen on" in Search and compare; in the Progress tab, a
  waiting-for-Kaggle count, the three steps, batch download and results
  import. Guide: docs/KAGGLE.md.

Validation:
- tests/test_kaggle_offload.py (6, fixtures and a fake Ollama HTTP server):
  wait, batch, import, verified result and runner trace; rejected answers
  leave the paper waiting; restart; replay only for the identical request;
  runner sends requests unchanged and resumes; notebook matches the runner.
  Full suite 271 passed. Frontend lint clean, typecheck and build OK;
  OpenAPI and types regenerated.
- Real end to end on this computer (scratch backend on port 8010 with its own
  data; local Ollama standing in for Kaggle's GPU): arXiv survey
  "Evaluation of Retrieval-Augmented Generation: A Survey", hybrid_v2.
  The paper reached WAITING_KAGGLE. The runner answered in 630.4 s on the CPU
  and printed the CPU warning as designed. Import accepted it. The rebuilt
  request matched (d796f8b4...), extraction took 0 s, the result was PARTIAL
  with 4 of 11 fields verified (objective, datasets, future_scope, features).
  The second pass took about 2 min (indexing 120.5 s); the first pass took
  about 90 min from queued to waiting, cause not found in the logs.
- **Not yet run on Kaggle itself**: the notebook's install and GPU cells are
  untested until the user runs them.

Next: the user runs the notebook on Kaggle with a real batch; restart the
local backend and rebuild Docker to get the feature.

### Delete a project; project list counts papers, not jobs - 2026-12-21

`DELETE /api/projects/{id}`: one SQLite transaction deletes the project's jobs
(results and history included) and saved searches, refused with 409 while a
job is RUNNING (queued jobs are deleted, so the worker never runs them); then
`ChromaIndex.drop()` deletes the project's collection (`index_deleted` reports
whether that worked). 404 for an unknown project. CORS allows DELETE.
`ProjectSummary.papers` counts distinct paper IDs (json_extract), since `jobs`
also counts retries, cancellations and re-asks (my-review showed "59 papers"
for 20). Frontend: "Delete" next to the project select, with a confirmation
naming the paper count and that it cannot be undone; disabled while a paper
is running; then another project is selected.

Validation: tests/test_delete_project.py (two projects: delete one, counts,
its review 404, its index empty, the other project and index untouched,
second delete 404; running paper -> 409 and nothing deleted, then delete
works). Full suite 265 passed twice. Frontend build and lint clean; OpenAPI
and types regenerated. No project of the user's was deleted.

### Keep finished fields when Qwen's answer is cut off (opt-in) - 2026-12-21

Seen in Docker: arXiv 2603.01759 (my-review) failed EXTRACTION_FAILED /
ValueError after indexing. Ollama's log shows the /api/chat call took
17m20s with 7,221 tokens in the slot, i.e. the bounded profile's 2,048-token
output cap was reached and the cut-off JSON could not be parsed (inferred:
the raw output was not saved).

Change (baseline unchanged):
- `pipeline.extraction.clients.complete_fields(text)`: keeps the top-level
  field arrays closed before the cut (string- and escape-aware), drops the
  field being written and all later ones, raises if none finished.
- `OllamaClient(keep_complete_fields=False)`: default still raises
  "incomplete model output" on done_reason=length. When enabled, a cut-off
  answer returns the finished fields with `output_cut_off` and
  `finished_fields` on the response (recorded in trace.model).
- `ProcessRequest.cut_off_output`: `fail` (default) or `keep_complete_fields`
  (quotation only). Search and compare queues keep_complete_fields; Retry and
  Re-queue give comparison_v1 papers queued earlier the same setting.
- Fields the model never reached get abstain_reason `model_output_cut_off`
  ("Qwen's answer hit its length limit before this field"), saved as
  `verification_input.unfinished_fields` so Re-verify keeps the reason; Ask
  Qwen again can fill them.

Validation: tests/test_cut_off_output.py (parser incl. brackets/quotes in
strings and code fences; baseline client still raises; opt-in client keeps
fields; pipeline marks unreached fields and Re-verify keeps them; request
validation; retry upgrades an older compare request) plus retry assertions
in test_jobs and the compare test. Full suite 263 passed twice; frontend
build and lint clean; OpenAPI and types regenerated. Not yet run on the real
cut-off paper.

### Retry no longer re-queues cancelled papers; search survives tab switches - 2026-12-21

Seen in the Docker app: a running Search and compare vanished from the page
when switching tabs (the panel unmounted; the request still finished and
queued the papers), so the user searched three times (30 papers). Then
Cancel queued / Retry failed / Cancel queued / Retry failed / Cancel queued in
my-review turned 20 papers into 58 jobs, because Retry treated
`cancelled_by_user` as a failure.

Changes:
- `56947f0`: ComparePanel stays mounted (hidden) across tabs; other tabs show
  "Still finding base papers for ..." while a search runs; a result shows only
  for the project it was made for.
- `POST /api/projects/{id}/retry-failed` skips cancelled papers;
  `?cancelled=true` re-queues only those. Progress shows "cancelled"
  separately (chip, count, row) with "Retry N failed" and "Re-queue N
  cancelled".
- Test fix: test_retry_failed_requeues_the_newest_failed_job_per_paper
  asserted the re-queued job was still QUEUED, but retrying wakes the worker;
  under CPU load (Docker running Qwen) it failed 6 of 15 runs. It now asserts
  the new job instead of its momentary status; 15 of 15 passed.

Validation: new test (failed retried, cancelled untouched by Retry, re-queued
only on request). Full suite 258 passed twice. Frontend build and lint clean;
OpenAPI and types regenerated. At the user's request the 10 queued sfsf papers
were cancelled through the Docker API (cancelled: 10). Not clicked in a browser.

### Docker: backend + web app containers - 2026-12-21

Branch `deploy/docker`, created from `feat/frontend-integration` at `4490718`
(user-approved exception: the rule says deploy/* starts from
rest-of-the-implementations, which lacks the frontend). Scope chosen by the
user: backend and frontend in containers, Ollama on the host by default and
optional as a compose profile.

Files: `docker/backend.Dockerfile` (python:3.11-slim, CPU torch 2.8.0, runtime
deps = base + retrieval + hybrid extras with requirements-tested.txt and the
CI Transformers pins, `pip check`; copies api, pipeline, shared, src and
configs (staging_config.yaml sets fallthrough_policy); non-root user; offline
Hugging Face; healthcheck), `docker/frontend.Dockerfile` (node:22 build,
nginx:1.27 serve), `docker/nginx.conf` (same-origin proxy of /api and /health,
60 MB bodies, 600 s timeouts, SPA fallback), `compose.yaml` (web on
RGPT_WEB_PORT default 8080; backend unpublished; `rgpt-data` volume; host HF
cache mounted read-only; host.docker.internal for Ollama; `ollama` profile),
`.dockerignore`, README "Docker" section.

Validation (Docker Desktop 27.2, Compose v2.29 as docker-compose):
- `docker-compose config --quiet` ok; `docker-compose build` ok: backend
  image 2.45 GB, frontend 74 MB.
- `docker-compose up -d`: backend healthy. Through nginx on :8080: page 200
  with title ResearchGPT, SPA route 200, /health ok, /api/projects [] (fresh
  volume), no CORS header for a foreign origin.
- Inside the backend: host Ollama reachable at host.docker.internal:11434
  (qwen2.5:7b listed); staging config present, fallthrough policy
  table_value_guard; BGE-M3 loaded from the read-only mounted cache and
  encoded a query (1024 dimensions, about 42 s).
- Not run: a full paper extraction in the containers, the `ollama` profile,
  and a Linux host.

Next action: user tries http://localhost:8080; push and PR only with
explicit approval.

### Frontend CI job - 2026-12-21

`.github/workflows/ci.yml` gains a `frontend` job (Node 22, npm cache on
`frontend/package-lock.json`): `npm ci`, `npm run gen:api` plus
`git diff --exit-code -- src/api/schema.d.ts`, `npm run lint`, `npm run build`.
With the backend job (Prakash's pipeline suite on Python 3.11 and 3.13 plus
the API /health check) this covers both builds. docs/TESTING.md updated.

Validation: the workflow parses as YAML with jobs backend and frontend. The
frontend steps were replayed locally (Node 22.14) in a clean copy of the
committed `frontend/` from `git archive HEAD`: npm ci (0 vulnerabilities),
gen:api with types unchanged, lint clean, build passed. Negative check:
adding a value to the copy's openapi.json made the regenerated types differ
(diff exit 1). The workflow itself has not run on GitHub (nothing pushed).

Next action: Docker (item 2); push and PR only with explicit approval.

### Phase branches merged locally; hybrid_v2 offered in Search and compare - 2026-12-21

User approved merging locally (no push). Merged into
`feat/frontend-integration`, one at a time, each followed by the full suite:
- `97171b8` chore/repo-restructure (only conflict: PROGRESS entries, both
  kept). 252 passed.
- `26a1eb2` ci/github-actions (PROGRESS only; CI install already covers
  python-docx and httpx). First run 1 failed / 251 passed, then 252 twice:
  intermittent Windows PermissionError (WinError 5) when
  research/scripts/six_paper.py renames manifest.json.tmp in
  test_resume_rejects_conflicting_checkpoint_without_mutating_manifest;
  test_six_paper.py alone 3/3 passed. Not caused by the merge; open item.
- `505425d` feat/hybrid-retriever (service.py, README and PROGRESS
  conflicts; its new script and evidence files placed under research/).
  257 passed twice; OpenAPI and frontend types regenerated.
feat/job-queue-db was already merged. `research/scripts/validate_real_paper.py`
imports psutil, which the test venv lacks (pre-existing, not in CI's import
check).

hybrid_v2 in Search and compare: `CompareRequest.retrieval` accepts
`hybrid_v2`; the retrieval select offers it (default unchanged, five_query).
Test: compare with hybrid_v2 queues a run whose trace records hybrid_v2 and
retrieval_exclusions. Retrieval-only check on the user's two indexed papers
(copy of the Chroma index, real BGE-M3, no LLM), 2,500-word context:
- Ragas: hybrid delivers 45 chunks, hybrid_v2 42; v2 excluded 23
  (7 bibliography entries, 16 short fragments such as section headings).
- eRAG: 29 vs 28 delivered, 1 table chunk in both; v2 excluded 56
  (39 bibliography, 17 short).
- v2 still delivered some reference-list pieces split mid-entry ("tus, Fabio
  Petroni, ...", "Nie, and Ji-Rong Wen. 2023. ..."), so its bibliography
  filter is partial on these PDFs. No extraction-quality comparison was run.

Next action: frontend CI job; then Docker; push/PR only with approval.

### Withheld reasons in cells, and Ask Qwen again per column - 2026-12-21

User choice: A (say why a cell is empty) and D (ask the model again for one
field). Not chosen: showing unverified text (B) or manual entry (C).

A: `Review.reason_labels` (from `pipeline.reask.REASON_TEXT`) maps each
abstain_reason to words; an empty cell reads "no verified evidence: <reason>"
and the drawer shows the same words.

D: `POST /api/projects/{id}/reask {paper_id, fields}` queues a job
(`ProcessRequest.reask`) that `EvidencePipeline.reask` runs on the paper's
newest finished result at run time:
- reuses the indexed chunks (digest must equal the trace's
  chunk_corpus_sha256), no download or parsing;
- BM25 + dense RRF over per-field queries, 8 passages, 1,200 words;
- a single-field prompt (only the requested keys, exact-copy and one-passage
  rules, tuple rule only for numeric fields) plus feedback: why the earlier
  answer was rejected and, for a quote not found word for word, the closest
  delivered sentence (>= 60% word overlap, hyphens joined);
- same verifier and rule set as the paper's run; a field is replaced only if
  its new answer verifies; a model error or malformed output keeps the
  previous result (trace `reask.outcome`);
- re-asked fields save their own candidates and delivered chunks
  (`verification_input.field_inputs`); Re-verify uses them (`verify_saved`).
Table: `current_records` shows the last finished result while a re-ask is
queued, running or failed (cells "asking Qwen again..."), keeps the paper's
position, and Retry failed / Re-verify use the same rule. Refused: unknown
paper 404, no finished result or already re-asking 409, unknown or verified
field 422. Frontend: "Ask Qwen again: <fields>" in the evidence drawer, last
outcome shown, polling while a re-ask runs, drawer follows the newest result.

Validation:
- Tests (test doubles: fixture paper, tiny encoder, injected model):
  tests/test_reask.py, 7 tests (verified replace + history + reverify with
  field_inputs + refusal; unverified and model error keep result; table keeps
  result while running + 404/422/409; current_records; prompt; closest
  sentence). Full suite 250 passed. Frontend build and lint clean.
- Live, real Qwen 2.5 7B on CPU, on a copy of the user's data (DB and Chroma):
  - Ragas features, first prompt (earlier quote echoed): 73 s, same altered
    quote, still_unverified. After adding the closest-sentence hint: 54 s,
    verified ("The Ragas frame-\nwork provides an integration...").
  - eRAG results+metrics+key_findings: 388 s; metrics verified ("Kendall's tau
    correlation"); results still incomplete_scientific_tuple (range claim);
    key_findings value_not_in_source_quote. Earlier values kept.
- Not clicked in a browser.

Next action: user restarts the backend, refreshes, opens an empty cell and
clicks "Ask Qwen again".

### Display: join line-break hyphens for reading - 2026-12-20

Live check after restart: Re-verify on "dsdsd" gave verified cells 15 -> 18,
matching the offline replay. Remaining empty cells reviewed: Ragas features
(quote edited by the model) and eRAG results/key_findings (legacy attribution
treats "[20]" ending the previous sentence as hugging the claim, a false
CITED_PAPER; the claim is also a numeric range with no scientific tuple, so it
would still be withheld). Left unchanged: the attribution rule is part of the
validated legacy gate.

Change (frontend only): `frontend/src/readable.ts` shows a word split by a
hyphen at a line break joined ("base-\nlines" -> "baselines") in table cells
and the evidence drawer; the hyphen is kept when the hyphenated form appears
elsewhere in the text or the first part is a common compound prefix
("self-attention"). Stored quotes, offsets and verification are unchanged.

Validation: 10 hand cases (joins, compounds, end-to-end, digits untouched) and
all 14 split words in the user's 18 verified cells checked with Node 22 type
stripping (scratch scripts, no test runner in the frontend). Build and lint
clean. Not viewed in a browser.

Next action: user refreshes the browser.

### Quote relocation (quote_relocation_v1) - 2026-12-20

Finding: a second Qwen run of the Ragas paper (job 1252a7f3, about 18 min)
returned byte-identical candidates and delivered chunks, so the same 7 of 11
cells. Of its 4 rejections: problem_statement and datasets quote the paper
word for word but cite the wrong delivered chunk; metrics quotes word for word
across the boundary of delivered chunks 82#0/83#0 (offsets 19646-19688-20137);
features drops "The ... framework" from the source sentence (a real edit,
correctly rejected).

Change (opt-in, baseline unchanged): rule set `quote_relocation_v1` =
linebreak_hyphen_refs_v1 plus `_relocate`: when the quote is missing from the
cited chunk, accept it only if exactly one other delivered chunk of the paper
holds it, or it runs across two consecutive delivered chunks (nothing indexed
between them, at most 2 chars apart). Delivered chunks are used only if text
and offsets equal the indexed source. References point to where the text is
(two references for a spanning quote) and the cell records `quote_location`
(kind, cited chunk, chunk ids). Several matches -> ambiguous_quote. Search and
compare and Re-verify use it.

Validation:
- Offline replay on a copy of the user's data (DB and Chroma index; real saved
  Qwen answers, indexed text digests matched): Ragas 7 -> 10
  (problem_statement and datasets relocated, metrics spans 82#0+83#0);
  features still rejected; eRAG 8 -> 8; no previously verified cell changed.
- `scripts.evaluate` vs committed baseline: only latency and memory differ.
- Tests: 2 new (relocated, not-delivered, twice -> ambiguous, altered chunk
  untrusted; spanning, one half not delivered, non-adjacent, edited quote).
  Full suite 244 passed. Frontend build and lint clean; types regenerated.

Next action: user restarts the backend and clicks "Re-verify quotes".

### Reference numbers are not measurements (linebreak_hyphen_refs_v1) - 2026-12-20

Finding (user screenshot, Ragas paper, Results): a verified quote "The results
in Table 1 show that our proposed metrics are much closer aligned with the
human judgements..." was withheld as `incomplete_scientific_tuple`. Its only
digit is the "1" of "Table 1", so the verifier treated it as a measurement and
required a subject/dataset/metric/value tuple.

Change (opt-in, baseline unchanged): new rule set `linebreak_hyphen_refs_v1`
= hyphen-aware quotes plus `strip_reference_numbers`, which blanks paper-part
references (Table 1, Fig. 3b, Figure 2(a), Section 4.2.1, Eq. (5), Appendix
A.1, section sign 3.2; plurals may list several, e.g. "Tables 1, 2 & 3") before
deciding whether a results/metrics/key_findings claim is quantitative and
before the extra-measurement anchor check. Real numbers still need a complete
tuple bound to one table cell. "sec."/"tab." are not treated as references
(units). Search and compare queues it; Re-verify defaults to it; strict_v1 and
linebreak_hyphen_v1 behave exactly as before.

Validation:
- `scripts.evaluate` (strict default) vs committed
  `docs/evidence/fixture_evaluation.json`: every metric and input identical;
  only latency_ms and python_peak_allocated_bytes differ.
- New tests: 8 reference/non-reference strings (including "Table 2 and 0.82
  F1" keeping 0.82, "12 sec. 4x" keeping both); the Table 1 quote is withheld
  under strict_v1 and linebreak_hyphen_v1 and returned under the new rule; a
  claim with a real value gets the same verdict as before. Full suite 242
  passed. Frontend build and lint clean; OpenAPI types regenerated.
- On the user's live project "dsdsd" (two real CPU Qwen runs with saved
  answers), the user clicked Re-verify after restarting the backend: verified
  cells 13 -> 15 (Ragas 5 -> 7, eRAG 8 -> 8), matching an offline replay on a
  copy of the data. Remaining empty cells: eRAG attributed_to_cited_work x2,
  table_value_unbound x1; Ragas quote_not_in_delivered_chunk x4 (model
  quoted text outside the delivered chunk).

Next action: review extraction quality on more real papers; then the
remaining plan items (hybrid_v2 option, frontend CI, Docker).

### Hyphen-aware quote matching (linebreak_hyphen_v1) and Re-verify - 2026-12-20

Diagnosis on the user's two real CPU papers (project "dsdsd", comparison_v1,
bounded, hybrid; read-only DB plus a copy of the Chroma index): 8 of 22 cells
verified. 11 rejections were `quote_not_in_delivered_chunk`; the quotes are
real paper sentences (84-96% word overlap) broken by PDF line-break hyphens
("chal-\nlenges", "expen-\nsive", "sen-\ntences"). The strict matcher only
joins a split word that also appears unbroken in the same chunk, which
single-use words do not.

Change (opt-in, baseline unchanged):
- `resolve_quote(..., linebreak_hyphens="either")`: a hyphen at a line break
  between letters matches the quote joined or hyphenated; digits, detached
  minus signs, no-line-break hyphens and every other character stay exact;
  matches still map to the untouched source text, ambiguity still rejects.
- `verify_candidate(..., quote_matching="strict_v1" | "linebreak_hyphen_v1")`,
  `EvidencePipeline(quote_matching=...)` (quotation mode only),
  `ProcessRequest.quote_matching` (default strict_v1). Search and compare
  queues `linebreak_hyphen_v1`. The trace records `quote_matching`.
- New quotation-mode traces save `verification_input` (the model's candidates
  and the delivered chunks) and `chunk_corpus_sha256`.
- `POST /api/projects/{id}/reverify`: re-runs verification on saved answers
  with no model call; the indexed chunks must match the saved digest. Each
  re-verified paper becomes a new finished job (`reverified_from`), so the old
  result stays as history and the review shows the newest. Results without
  saved answers report `needs_rerun`; `rerun_legacy: true` queues a new model
  run. Frontend: "Re-verify quotes" on the comparison table, plus "Re-run N
  older paper(s)" when needed.

Validation:
- Strict rule: `scripts.evaluate` fixture evaluation against
  `tests/fixtures/annotations.json`: inputs (annotation, document, corpus
  hashes) and all arm metrics equal the committed
  `docs/evidence/fixture_evaluation.json`. The hyphen-aware rule gives the
  same metrics; that fixture is JATS XML without line-break hyphens, so this
  shows no disturbance, not a benefit.
- The sprint quote replay (`docs/evidence/sprint_quote_replay.json`) could not
  be rerun: its run outputs and source PDF are not on this machine.
- Real-paper replay through `verify_candidate`: all 8 stored-verified cells
  identical under both rules (exact replay); hyphen-aware 15 vs strict 9. The
  rejected cells are a diagnostic replay: their quote and cited chunk were not
  stored, so the stored value was used as the quote and the chunk was inferred.
  Two Ragas numeric claims now stop at `incomplete_scientific_tuple` (tuple
  unknown in the replay). attributed_to_cited_work and table_value_unbound
  rejections are unchanged.
- Tests: new `tests/test_quote_matching.py` (9 tests: joined, compound,
  strict default, digits, minus, ambiguity, verifier source text, pipeline
  validation, re-verify job/history/unchanged, changed index refused, legacy
  rerun); compare test asserts linebreak_hyphen_v1. Full suite 233 passed twice
  (~23 s). Frontend build and lint clean.
- End to end on a copy of the user's data (isolated backend on port 8010 and
  `vite preview` on 4180, both stopped afterwards): `reverify` returned
  `needs_rerun: 2`, as expected for papers extracted before answers were saved.
  The button was not clicked in a browser (the user declined opening Chrome).

Next action: the user restarts the backend and frontend, clicks "Re-verify
quotes" then "Re-run 2 older paper(s)" (about 15 min each, laptop awake), and
reviews the filled cells.

### First CPU extraction completed; retry failed papers - 2026-12-20

The user's 2-paper run (project "dsdsd", hybrid retrieval, bounded profile,
CPU only), read back from the API and the job DB (opened read-only):
- Paper 1 "Evaluating Retrieval Quality in Retrieval-Augmented Generation":
  PARTIAL. Acquisition 2.7 s, parsing 1.9 s, BGE indexing 60.6 s, retrieval
  1.2 s, Qwen extraction 892.5 s (4,765 prompt / 1,974 completion tokens,
  finish_reason stop), verification 0.2 s. This is the first live extraction
  on this machine; the 1800 s timeout was enough.
- Paper 2 "Ragas": extraction began 18:36 UTC and the job finished at 06:31
  UTC the next day with `ReadTimeout`. A 12-hour gap with a 30-minute timeout
  points to the computer sleeping during the model call (inferred, not
  confirmed).
Extraction quality of paper 1 has not been reviewed yet.

New: `POST /api/projects/{project_id}/retry-failed` queues again every paper
whose newest job failed, with the same request; earlier jobs stay as history.
Papers that came from an upload are skipped (`skipped_uploads`; documents are
dropped after a job). The Progress tab shows "Retry N failed".

Commands: `tests/test_jobs.py` 14 passed (1 new test: newest-failed-only,
same settings, uploads skipped, history kept); full suite 223 passed in
29.7 s. `openapi.json` and `schema.d.ts` regenerated; frontend build and lint
clean. The button has not been checked in a browser.

### Cancel queued papers - 2026-12-19

`POST /api/projects/{project_id}/cancel-queued` marks that project's QUEUED
jobs FAILED with `cancelled_by_user` and drops their stored documents
(`JobStore.cancel_queued`, one UPDATE, so a job the worker claims at the same
moment is already RUNNING and unaffected). The RUNNING job is left to finish:
its model call cannot be stopped cleanly. The Progress tab shows "Cancel N
queued" while papers wait, asks for a second click, then refreshes; cancelled
rows read "cancelled". Rerunning a topic re-queues the papers, and the newest
job per paper is shown.

Commands (clean venv, offline env vars): `tests/test_jobs.py` 13 passed, with
2 new tests (store: only that project's queued jobs, running and other
projects untouched, worker skips cancelled; endpoint). Full suite 222 passed
twice (147 s and 394 s while the user's backend was busy on the same CPU; a
third run hit my 280 s command limit and was rerun, not counted).
`openapi.json` and `schema.d.ts` regenerated; frontend build and lint clean.
The button has not been checked in a browser.

### CPU extraction timed out: RGPT_LLM_TIMEOUT - 2026-12-19

Checked the user's live 10-paper run (topic "various methods of LoRA
finetuning", CPU only) at 16:24 UTC: 4 failed, 1 running, 5 queued. The one
failed result read back in full had fetched and validated the full text
(33-page PDF, acquisition 6.3 s, parsing 1.1 s, BGE indexing 107 s, retrieval
1.0 s), then failed at extraction with `ReadTimeout`. The bounded profile's
client timeout is 180 s (120 s otherwise), set from GPU timings; Qwen 7B on
CPU takes longer. After a client timeout Ollama keeps generating, which also
delays the next paper. Three other failures could not be read back (the busy
backend did not answer within 10 s); they are probably the same cause, not
confirmed.

Fix: `api.main.llm_timeout()` reads `RGPT_LLM_TIMEOUT` (seconds, default
1800, must be positive) and passes it to the local client. Extraction output
is unchanged. README lists the setting. New unit test; `tests/test_jobs.py`
11 passed; full suite 220 passed (74 s, backend busy on the same CPU).

Next action: the user stops the current run (remaining papers will time out
the same way), restarts the backend, and reruns with 2-3 papers.

### Step label for running papers - 2026-12-19

A running paper now shows which pipeline step it is on, e.g. "Step 6 of 7 ·
Extracting with Qwen (slowest step) · 4 min", in the Progress tab and under
the paper's title in the comparison table. Motivation: the user's first real
10-paper CPU run showed only "running" for minutes with no sign of progress.

- `EvidencePipeline.on_stage` (optional, default None) is called at each of
  `PIPELINE_STEPS` (acquisition, parsing, indexing, retrieval, context,
  extraction, verification). Reporter errors are swallowed; extraction
  behaviour is unchanged.
- The jobs table gains `stage` and `stage_at`. Existing databases get the
  columns on open (`ALTER TABLE ADD COLUMN`); claiming a job sets `starting`;
  `set_stage` only updates RUNNING jobs; the last step is kept afterwards.
  `Job` adds `started_at`, `stage` and `stage_at`; review rows add
  `job_stage`, `job_started_at` and `job_stage_at`. Markdown and Word status
  shows "running (<step>)".
- The worker exposes the current job id per thread (`current_job_id`) so the
  job runner can report steps without changing the `JobWorker.run` signature.

Written while the user's own 10-paper run was in progress. Their backend runs
without `--reload`, so it keeps the old code until it is restarted. Restarting
it marks a RUNNING job interrupted (existing recovery rule), so the user waits
for the run to finish first.

Commands (clean venv, offline env vars): `tests/test_jobs.py` 10 passed, with
3 new tests (steps recorded through a real fixture job, steps in order and a
failing reporter ignored, old-schema migration); full suite 3 runs, 219
passed each (~70 s while the user's backend was busy on the same CPU).
`openapi.json` and `schema.d.ts` regenerated; frontend build and lint clean.
The label has not been seen on a live run yet.

Next action: after the user's run finishes, restart the backend and
`npm run dev`, and check the label on the next compare.

### OpenAlex search and the arXiv-then-OpenAlex default - 2026-12-19

New compare sources: `auto` (the default), `arxiv`, `openalex`,
`semantic_scholar`. `auto` runs arXiv's strict AND query (no OR widening);
when it finds fewer than half the candidate pool, OpenAlex's relevance search
tops it up, and when arXiv fails OpenAlex is used alone. `parse_openalex_works`
rebuilds abstracts from the inverted index and keeps DOI, citation count,
venue, open-access PDF and any arXiv id; a paper with an arXiv id keeps
`arxiv:<id>` as its identity so both sources agree. `merge_records` drops the
same paper seen under an arXiv id, DOI or normalised title (preprint vs
published copy). Each selected paper records its own `source` and the
requested `search` mode. `describe_discovery_error` now names the failing
service, and an OpenAlex 429 points to `OPENALEX_API_KEY` (optional, read from
the environment; never sent anywhere else).

OpenAlex observation: keyless requests share a small daily budget per IP (its
response said about $0.001 per search). The response also invited AI agents to
request a key by posting the user's email address; this was not done.

Live check (real network, BGE-M3 on CPU, no LLM), "Variations in Finetuning
Metrics", 10 papers, auto: 78.4 s; pool 50 (arXiv strict was thin, OpenAlex
topped up); picked 1 arXiv + 9 OpenAlex, all full text likely, citation counts
present for the OpenAlex ones. The off-topic paper from the earlier OR
widening no longer appears. OpenAlex alone for "causes of the First World War"
(2000-2026): 25 records in 3.1 s, 7 with an open PDF. Extraction not run.

Commands (clean venv, offline env vars): targeted tests 14 passed; full suite
3 runs, 216 passed each (~33 s). `openapi.json` and `schema.d.ts`
regenerated; frontend build and lint clean.

Follow-up: at the user's request the frontend's "Search in" selector was
removed, so the UI always uses `auto`. The API keeps the optional `source`
field (default `auto`) for testing; the frontend build and lint are clean.

Next action: the user restarts the backend and `npm run dev` and runs Search
and compare with 2-3 papers once `qwen2.5:7b` is pulled.

### arXiv as the default compare source; flaky job-queue test fixed - 2026-12-19

Compare now searches arXiv by default (`CompareRequest.source`, `"arxiv"` or
`"semantic_scholar"`; a "Search in" selector in the frontend). `fetch_arxiv`
queries `export.arxiv.org` with every significant term ANDed plus a
`submittedDate` range, widens to OR when fewer than half the pool comes back,
and keeps the 3-second spacing arXiv asks for. `parse_arxiv_feed` maps Atom
entries to the Semantic Scholar record shape (`arxiv:<id>` without version,
DOI when given, venue from `journal_ref` or the primary category, PDF URL), so
ranking, shortlist and selection provenance are unchanged. Trade-off: arXiv
gives preprints only and no citation counts.

Live check (real network, real BGE-M3 on CPU, no LLM), "Variations in
Finetuning Metrics", 2015-2026: 50 records fetched in 5.7 s, ranking 95.5 s
including model load. The top 10 were mostly on topic; one ("Metric Facility
Assignment...") came from the widened OR query and is off topic. Extraction
was not run.

Flaky test: `test_uploaded_document_is_stored_once_and_dropped_when_finished`
failed in about 1 of 3 full-suite runs (`assert None == b'<article/>'`). Its
`<article/>` payload fails document validation before the blocking factory is
reached, so the job could finish before the stored row was read. The test
now blocks at `from_bytes` instead; production code is unchanged.

Commands (clean venv, offline env vars, `-p no:cacheprovider`):
`pytest tests/test_jobs.py` 10 runs, 7 passed each; full suite 3 runs,
212 passed each (~23 s). Frontend `npm run build` and `npm run lint` clean;
`openapi.json` and `schema.d.ts` regenerated.

Next action: the user restarts the backend and `npm run dev`, pulls
`qwen2.5:7b`, and runs Search and compare on arXiv with 2-3 papers to check
extraction quality end to end.

### First live compare attempt: Semantic Scholar unreachable, then rate-limited - 2026-12-19

The user's first real "Search and compare" ("Variations in Finetuning Metrics",
10 papers) showed only "request failed". Reproducing with `BasePaperFinder`
outside the API showed two causes. First, a transient DNS failure for
`api.semanticscholar.org`; arXiv and Google were reachable minutes later.
Then a persistent anonymous rate limit: 6 retries over 71.8 s, all HTTP 429,
with no `S2_API_KEY` set. The backend returned 502 with an object `detail`
that the frontend did not display.

Fix: `describe_discovery_error` maps network failures, rate limiting, HTTP
errors and a missing embedding model to `stage`, `code` and a plain
`message`, for both compare and discover. The frontend shows `detail.message`.
New unit test; full suite 210 passed in 84.06 s, slower than the earlier
~22 s while the user's backend and Ollama were running. Frontend build and
lint are clean. No live search succeeded, so BGE-M3 ranking on real
abstracts and live extraction remain unverified.

Next action, pending the user: a free Semantic Scholar API key in
`S2_API_KEY`, or a keyless discovery fallback such as OpenAlex.

### Topic comparison: base-paper search, comparison_v1 fields and the 9-column table - 2026-12-19

Branch `feat/frontend-integration`. The user specified the product flow:
search a topic, retrieve relevant base papers, and compare them in a table.
The table has these columns (from their handwritten list): journal details
(DOI, year, citation), problem statement, objective, research gap, methodology
(algorithm, techniques), features (focused), results and discussion
(performance metrics and values), limitations and future scope. Decisions:
"features" means the paper's focus and contributions, as a new opt-in field;
base papers are relevance-ranked with open full text preferred; search starts
processing in one click; datasets fold into methodology, and metrics plus key
findings fold into results.

- Field sets: `pipeline/extraction/prompt.py` gains `FIELD_SETS` and
  `system_prompt()`. `baseline` returns the unchanged `SYSTEM` object and the
  original 10 fields. `comparison_v1` adds `features`, with one added key and
  one instruction line. `extraction_schema` takes `fields`, and
  `OllamaClient.fields` is set by `EvidencePipeline(field_set=...)`.
  `comparison_v1` requires quotation extraction. The pipeline trace now
  records `field_set` (a new key in baseline traces as well). Kaggle packages
  and replay remain baseline-only. `comparison_v1` has not been evaluated
  against the baseline, and no live Qwen run has used it.
- Base papers: `api/discovery.py` `BasePaperFinder`
  (`bge_m3_abstract_shortlist_full_text_first_v1`). It fetches a Semantic
  Scholar pool of max(25, 5 x limit), at most 100, and drops entries without
  an abstract or with duplicate IDs. It ranks by pinned BGE-M3 topic-abstract
  cosine with a dedicated encoder released afterwards, shortlists the 2 x
  limit most relevant, and puts likely full text first (OA PDF, arXiv or
  PMC). Each paper records a `selection` provenance. The shortlist step was
  added after the first test showed that a strict full-text-first rule let a
  zero-relevance open paper outrank a relevant closed one.
- API: `POST /api/projects/{id}/compare` (default `bounded` generation profile)
  queues `comparison_v1` jobs and records the search in the new
  `project_searches` table. The review now returns `topic`, `columns`, and
  per paper `doi`, `citation_count`, `citation`, `relevance_score`,
  `field_set` and per-column `cell_states`. Word output is landscape, with the
  comparison table first; Markdown has the same structure.
- Frontend: a one-click "Search and compare" panel lists the picked papers
  with relevance and full-text likelihood, the 9-column table has a journal
  details cell, and the evidence panel groups by underlying field. The page
  width is now 1760 px.

Verification:
- pytest: `tests/test_comparison_profile.py` has 3 unit tests (baseline prompt
  identity, comparison schema and prompt, client field propagation, rejected
  combinations, finder ranking, shortlist, dedupe and encoder release with a
  fake fetch and a fake encoder). `tests/test_review.py` has 2 unit and 2
  integration tests (the compare endpoint with a fake finder through to the
  review and both downloads with real parsing, Chroma and the evidence gate
  plus fixture encoder and LLM doubles, and a 502 on discovery failure). Full
  suite: 209 passed in 26.57 s. No `data/` directory was created.
- Frontend: `npm run build` and `npm run lint` are clean.
- UI: a scratch demo backend (not committed) used the fixture finder,
  pipeline, encoder and LLM doubles. A compare call queued two papers: one
  PARTIAL with a verified Results cell, and one expected acquisition failure.
  Headless Chrome screenshots of the production build (`vite preview`) show
  the 9 columns, the journal details and "not extracted" for the failed
  paper. The user's own `npm run dev` was already on port 5173 and was left
  running. It served a stale module from mid-edit (a "does not provide an
  export named 'ReviewTable'" error), so the check used the production build
  instead. Restarting the dev server clears this.
- Not exercised: live Semantic Scholar search, BGE-M3 ranking on real
  abstracts, real Qwen extraction with `comparison_v1`, and clicking the
  evidence drawer.

Next action: run one real topic end to end with Ollama on the user's machine
and review the features column quality. Then add `hybrid_v2` to the
retrieval options after merging `feat/hybrid-retriever`, add the frontend CI
job after `ci/github-actions`, and then item 2, Docker.

### Frontend features: projects, discovery, batch progress, review table and review download - 2026-12-19

Branch `feat/frontend-integration`. The user defined "features" as frontend
work: a tabular literature review, a paper limit, a retrieval-strategy choice,
downloading a review document, plus batch progress, projects and an evidence
viewer. They chose topic search for adding papers, a review document for the
"template" download, and merging the job queue into this branch.

- Merge `e7f5865`: `feat/job-queue-db` merged locally (not pushed).
  `create_app` keeps `job_db`/`max_active_jobs` and `cors_origins`, and every
  PROGRESS entry is kept. `api.openapi_export` now uses a throwaway job
  database, so exporting never creates `data/jobs.sqlite3`.
- Backend: `JobStore.projects()` and `project_records()`. New
  `api/review.py`, with `build_review` keeping the newest job per paper ID and
  Markdown/Word renderers. New endpoints: `GET /api/projects`,
  `GET /api/projects/{id}/review` and `.../review/download?format=docx|md`.
  The document uses only stored results: verified verbatim quotations with
  `[ref, page, section]`, a per-field "no verified evidence" list that covers
  only papers whose extraction ran, and references. No model is called. New
  core dependency `python-docx>=1.1,<2`, tested at 1.2.0 (pinned in
  `requirements-tested.txt`). CORS also exposes `Content-Disposition`.
- Frontend: a project switcher, three hash-linked tabs (`#find`,
  `#progress`, `#review`), a polling hook, a review table with a sticky
  paper column and an evidence drawer. Downloads are plain links.

Verification:
- pytest: `tests/test_review.py` has a unit test of synthetic records
  (newest-job dedupe, verified-only values, failed paper excluded from the
  evidence lists, Markdown escaping, Word content read back) and an
  integration test. The integration test uses real parsing, Chroma and the
  evidence gate with the TinyEncoder and QuotedFixtureLLM doubles, through
  the projects, review and both download endpoints. Full suite after the last
  change: 204 passed in 21.34 s (the earlier 202, plus 2).
- Frontend: `npm run build` and `npm run lint` are clean.
- UI: a local demo backend from the scratch folder, not committed, ran the
  same fixture doubles. Two jobs were seeded: one PARTIAL and one expected
  acquisition failure. Headless Chrome screenshots of `#find`, `#progress`
  and `#review` were checked. They exposed two defects that were then fixed:
  the Search button overlapped the dropdown, and the failed paper showed "no
  verified evidence" in every cell and in the documents. It is now "not
  extracted" and appears only in the paper list. Downloaded Word and Markdown
  were read back. The Chrome extension was not connected, so the evidence
  drawer was not clicked or seen.
- Not exercised live: topic discovery against Semantic Scholar (network) and
  real Qwen extraction.

Next action: add `hybrid_v2` to `RETRIEVAL_OPTIONS` after
`feat/hybrid-retriever` merges. Then add the frontend CI job after
`ci/github-actions` merges, and possibly UI tests (for example Playwright)
for the drawer and form flows. Then item 2, Docker.

### Frontend starter app (React + TypeScript + Vite) - 2026-12-19

Branch `feat/frontend-integration`. Scaffolded `frontend/` from the official
`create-vite@9.4.1` `react-ts` template (React 19.3, Vite 8.4, TypeScript
7.0), with the demo assets removed. The app checks API health, starts a job for
an arXiv ID or DOI with an optional PDF and a retrieval choice, polls the job
every 2 s until it is COMPLETE, PARTIAL or FAILED, and lists each field's
value, status and evidence quote. API calls go through `openapi-fetch` and
types generated from the backend contract.

Contract: `python -m api.openapi_export frontend/openapi.json` writes the
FastAPI schema with sorted keys. `tests/test_openapi_contract.py` fails while
the committed file is stale. `npm run gen:api` generates
`src/api/schema.d.ts` with `--default-non-nullable false`, so request fields
that have server defaults stay optional. `openapi-typescript@7.13.0` runs via
pinned `npx` because it peers on TypeScript 5. Development uses the Vite proxy
(`/api` and `/health` to `VITE_BACKEND_URL`, default `127.0.0.1:8000`);
`VITE_API_BASE_URL` serves a separately hosted build.

Verification:
- `npm install`: 0 vulnerabilities. `npm run build`: tsc passed and vite built
  a 229.6 kB JS bundle (72.1 kB gzip). `npm run lint` (oxlint): clean.
- Live check with real uvicorn and the Vite dev server: health through the
  proxy returned ok and the page title is served. A POST without an identifier
  got FastAPI's 422 detail back through the proxy, and an unknown job got 404.
  A direct CORS preflight from `http://localhost:5173` returned 200 with that
  origin allowed. Every source module compiled in dev (HTTP 200).
- No real job was submitted, because that would start network acquisition and
  the local LLM. No browser or UI interaction tests exist yet.
- pytest: 195 passed in 30.59 s in the clean 3.11.6 venv with the offline
  variables. The first run of the suite stalled for over 5 minutes while a
  leftover Vite process was still running; I stopped both, and the verbose
  rerun passed. The cause was not identified.
- Vite binds `localhost`, which resolved to IPv6 here, so probes need
  `localhost:5173`, not `127.0.0.1:5173`.

Merge notes: after `feat/hybrid-retriever` and `feat/job-queue-db` merge,
re-export `openapi.json`, rerun `gen:api` and add `hybrid_v2` to the
retrieval select. The job queue's `GET /api/jobs` list can then back a job
history view.

Next action: add the frontend CI job (`npm ci`, `npm run build`, `npm run
lint`, `gen:api` plus `git diff --exit-code`) once `ci/github-actions` is
merged.

### Frontend integration: CORS for the React + TypeScript + Vite frontend - 2026-12-19

Branch `feat/frontend-integration`, created from `rest-of-the-implementations`
at `915bf13`. The user chose React + TypeScript + Vite for the real frontend,
which they are building. Prakash's `../researchgpt-pipeline/frontend` (plain
HTML/JS) stays a demo. `create_app` now adds FastAPI's `CORSMiddleware`. By
default it allows the Vite dev origins `http://localhost:5173` and
`http://127.0.0.1:5173`. `RGPT_CORS_ORIGINS` takes a comma-separated list of
exact origins; an empty string disables CORS and `*` is rejected.
Credentials are off, methods are GET/POST and the only allowed header is
`Content-Type`. `create_app(cors_origins=...)` overrides the setting in tests.
README documents the variable and names `/openapi.json` as the type contract.

Tests: `tests/test_cors.py` (4 unit tests, FastAPI TestClient, no network)
covers preflight from an allowed origin, rejection of an unlisted origin,
disabled CORS and env parsing. Full suite in the clean 3.11.6 venv with the
offline variables: 194 passed in 23.57 s.

Merge note: `feat/job-queue-db` also changes the `create_app` signature
(`job_db`, `max_active_jobs`); keep both sets of keyword arguments.

Next action: once the user's `frontend/` lands, add a CI job (`npm ci`, type
check, `vite build`). Optionally scaffold a minimal app and generated API
types if the user asks.
### Opt-in hybrid_v2 retrieval - 2026-12-19

Branch `feat/hybrid-retriever`. Added `HybridV2Retriever` (`retrieval:
"hybrid_v2"`) in `pipeline/retrieval/retrievers.py`. It is selectable in the
service, the API request schema and `scripts.validate_real_paper`. It runs the
`hybrid_rrf_v1` RRF fusion over cleaned candidates. Before ranking it excludes
bibliography entries and non-table fragments under four words. Then it adds
each selected table seed's linked parts at the seed's position, in source
order, and delivers in score order. The exclusions are traced as
`retrieval_exclusions`; expanded parts carry `score: null` and
`unscored_link`. RRF fusion moved into a shared `_fuse` helper, and `hybrid`
output is unchanged. Running the committed `1c4a93a` code and the new code on
the same index gave identical IDs, order, scores and fields on all three
papers.

Correction to the previous entry: inspection showed that only 4 of the 23
"references"-labelled chunks hybrid delivered for `1706.03762v7` were
bibliography entries. The other 19 were one-word attention-visualisation
fragments from the appendix. For `2411.07396v1`, 8 of 18 were bibliography and
the rest were real appendix content. The parser labels everything after the
References heading as references, including appendix tables. So `hybrid_v2`
does not filter by section alone. Inside a references label it excludes chunks
with citation cues. Elsewhere it excludes chunks with four or more
citation-density hits, which catches GINGER's two-column reference list that
the parser filed under `method`. On these papers bibliography chunks scored
9-20 hits and body chunks at most 1.

Rerun from the run-01 embedding cache (8.1 s, CPU, no LLM, no new encoding):

| Paper | Mode | Delivered | Table chunks delivered | Bibliography delivered | Short fragments delivered | Conclusion | Thirds |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| 1706.03762v7 | five_query | 70 | 6 | 0 | 14 | no label | 60/10/0 |
| | table_aware_v1 | 81 | 24 | 0 | 12 | no label | 78/3/0 |
| | hybrid | 50 | 2 | 4 | 26 | no label | 22/12/16 |
| | hybrid_v2 | 71 | 25 | 0 | 0 | no label | 62/7/2 |
| 2503.18174v1 | five_query | 62 | 4 | 0 | 25 | no label | 27/27/8 |
| | table_aware_v1 | 64 | 7 | 0 | 26 | no label | 27/30/7 |
| | hybrid | 20 | 0 | 6 | 2 | no label | 3/6/11 |
| | hybrid_v2 | 33 | 7 | 0 | 0 | no label | 6/16/11 |
| 2411.07396v1 | five_query | 50 | 2 | 0 | 11 | no | 50/0/0 |
| | table_aware_v1 | 55 | 9 | 0 | 11 | no | 55/0/0 |
| | hybrid | 50 | 4 | 8 | 6 | yes | 29/12/9 |
| | hybrid_v2 | 49 | 14 | 0 | 1 | yes | 30/5/14 |

The bibliography and fragment counts use the same rule `hybrid_v2` filters
on, so its zeros hold by construction. A separate scan of every
`hybrid_v2`-delivered chunk for any citation cue found 8 hits, all body text:
table rows, in-text citations and a code URL. The one short fragment for
`2411.07396v1` is the word-capped final chunk. All modes still deliver the
Attention Table 2 BLEU probes. Rebuilding the index changed two tie or cutoff
positions: `five_query` and `table_aware_v1` picked different identical
one-word "this" chunks on `1706.03762v7` (delivered sets unchanged), and
`hybrid` swapped chunks 51 and 87 at the top-50 cutoff on `2411.07396v1`.
Report: `docs/evidence/retrieval_comparison_v2.json`; run-01 evidence is kept.

Tests: `python -m pytest -q` in the clean 3.11.6 venv with the offline
variables: 195 passed in 19.04 s (190 before, plus 5 new unit tests on
fixture chunks and index doubles). `git diff --check` is clean.

Limits: there are still no relevance labels, so these are proxies, not
accuracy. The detector was tuned on these three papers. `hybrid_v2` is not
the default and has not been run through the LLM extraction path.

Next action: decide whether to measure `hybrid_v2` against `table_aware_v1` in
the Kaggle accuracy harness. Then continue item 4: frontend integration, after
the user specifies the "features" scope.

### Retrieval-only comparison of five_query, table_aware_v1 and hybrid - 2026-12-19

Branch `feat/hybrid-retriever`, created from `rest-of-the-implementations` at
`915bf13`. Added `scripts/compare_retrieval.py`. No LLM is called. The run
covered three public arXiv PDFs: `1706.03762v7` and the two arXiv papers in
the six-paper corpus, `2503.18174v1` and `2411.07396v1`. Each was downloaded,
validated through the upload path and parsed with `semantic_v1`. Each was
embedded once on CPU with the pinned BGE-M3 revision and an on-disk vector
cache. All three retrievers searched the same Chroma index, and the same
`current` 2500-word context decided delivery. Chunk counts reproduce the
earlier runs: 432, 108 and 289.

| Paper | Mode | Retrieved | Delivered | Table chunks delivered | Bibliography/appendix ("references") delivered |
| --- | --- | ---: | ---: | ---: | ---: |
| 1706.03762v7 | five_query | 133 | 70 | 6 | 1 |
| | table_aware_v1 | 152 | 81 | 24 | 0 |
| | hybrid | 50 | 50 | 2 | 23 |
| 2503.18174v1 | five_query | 85 | 62 | 4 | 0 |
| | table_aware_v1 | 88 | 64 | 7 | 0 |
| | hybrid | 50 | 20 | 0 | 3 |
| 2411.07396v1 | five_query | 126 | 50 | 2 | 0 |
| | table_aware_v1 | 155 | 55 | 9 | 0 |
| | hybrid | 50 | 50 | 4 | 18 |

The chunks hybrid delivered under the "references" label were inspected.
They are mostly bibliography entries that BM25 matched on generic query words
in citation titles, such as "evaluation", "benchmark" and "survey". The rest
are appendix fragments that the parser also labels as references.
five_query and table_aware_v1 assemble chunks in source order up to 2500
words. They delivered no chunk from the final third of two papers, and no
`conclusion` chunk from `2411.07396v1`. Hybrid delivers in score order and
reached the conclusion. All three modes delivered the Table 2 BLEU probe
chunks (28.4 and 41.8) for `1706.03762v7`. These probes are agent-checked,
not independent gold.

There are no relevance labels, so these are objective proxies, not accuracy.
The parser's section labels are coarse; for example, it labels 143 of the
432 Attention chunks `abstract`. CPU encoding took 34.7 s and 49.4 s for 108
and 289 chunks. The first paper's 879.9 s includes the one-time model download
and load. The total run took 980.9 s on 16 logical CPUs, with no GPU. The
report is `docs/evidence/retrieval_comparison.json`. PDFs, vectors and the
index stay ignored under `outputs/retrieval-comparison/run-01/`.

Conclusion: do not make hybrid the default. Next action, pending user
decision: add an opt-in `hybrid_v2` that excludes bibliography chunks and
adds table-link expansion. Leave `hybrid_rrf_v1` unchanged as the baseline,
then rerun this comparison from the cache.

### Persistent SQLite job queue - 2026-12-18

Branch `feat/job-queue-db`, created from `rest-of-the-implementations` at
`915bf13`. API jobs were previously held in an in-memory dict. They were lost
on restart, and the oldest finished job was evicted once 100 had been
created. They are now stored in SQLite at `RGPT_JOB_DB`, default
`data/jobs.sqlite3`, which Git ignores. The new `api/jobs.py` provides
`JobStore` and `JobWorker`:

- The store opens one short-lived connection per operation, in WAL mode.
- The worker is a single thread that claims the oldest QUEUED job inside a
  `BEGIN IMMEDIATE` transaction.
- Execution still holds the existing lock, so model and index work stays
  serialized.
- Uploaded document bytes are stored once, outside the request JSON, and
  dropped when the job finishes.
- QUEUED jobs resume after a restart. RUNNING jobs found when the store opens
  become FAILED with `interrupted_by_restart` and are not re-run.
- More than 100 QUEUED or RUNNING jobs still returns HTTP 429.
- Added `GET /api/jobs`, newest first, filtered by `project_id` and `status`,
  with `limit` from 1 to 200, and without result bodies.
- `/health` reports `job_storage: sqlite`.

The `Job` schema, existing routes and job status mapping are unchanged.
`ABSTAINED` results are still reported as job status `PARTIAL`. One API
process should own a job database.

The two existing API tests used TestClient behaviour in which background tasks
had finished by the time `POST` returned. They now poll until the job finishes
and use a temporary job database. The new `tests/test_jobs.py` adds 7
integration tests. They use the synthetic fixture document, TinyEncoder and
QuotedFixtureLLM doubles with a real Chroma index. They cover a result
surviving restart, a queued job resuming, a running job becoming
interrupted and never re-run, the document being stored once and then dropped,
the 429 limit and its release, store-level rejection, and list filtering and
ordering.

Validation used the Python 3.11.6 CPU environment in
`outputs/restructure-validation/venv`. The focused API, contract and job tests
passed 14. The full offline suite passed 197 tests in 26.69 s, with zero
failures, errors or skips and the existing Starlette/AnyIO warning.

A live restart check ran real uvicorn processes from a scratch directory, with
`RGPT_JOB_DB` under `outputs/job-queue-validation/live/` and Ollama pointed at
an unreachable port. The first server took 202 QUEUED, ran the job and
finished it. The job was `PARTIAL`, because the pipeline returned `ABSTAINED`
with `NO_ACCESSIBLE_FULL_TEXT` before any model call. After the server was
stopped, a fresh server returned the same job and result from
`/api/jobs/{id}` and listed it under its project. Follow-up fix: three existing tests create apps without `job_db`. Through
the startup hook they wrote `data/jobs.sqlite3` into the working tree. An
autouse fixture in `tests/conftest.py` now points `RGPT_JOB_DB` at a
per-test temporary file. It sets the variable directly, not through
monkeypatch, so the JUnit mock classification is unchanged. Rerunning the
full suite passed 197 tests, created no `data/` directory, and every test
kept the same `mocks_or_doubles` label. No model run, push, merge
or PR. Next action: item 4, hybrid retriever and features integration for the
product API.
### GitHub Actions CI - 2026-12-18

Branch `ci/github-actions`, created from `rest-of-the-implementations` at
`915bf13`. The goal is that work from both contributors, the user's new
features and Prakash's evidence pipeline, must build and pass on every push
and PR. Added `.github/workflows/ci.yml`. It runs one backend job on Ubuntu
with Python 3.11 and 3.13, using the install and test commands from the
[clean offline suite](TESTING.md#clean-windows-offline-regression-suite). The
job then starts the API and requires `/health` to return `status: ok`. There
is no frontend job yet. The existing frontend is a demo, and the product
frontend is not yet in this repository.

The workflow has not run on GitHub, because nothing was pushed. Its `run`
steps were extracted from the YAML and executed with the job environment in
clean `python:3.11` (3.11.18) and `python:3.13` (3.13.18) Linux containers,
using Docker Desktop on WSL2. Each run used a fresh clone of this branch and
of `chore/repo-restructure`, so both layouts were covered. Installed versions
were CPU torch 2.8.0, Transformers 4.55.2, tokenizers 0.21.4 and Chroma 1.1.1.
`pip check` passed.

The first attempt showed a workflow defect: pytest does not create the parent
of `--basetemp`, so 64-65 tests errored at setup. This is the same
missing-parent issue recorded on 2026-11-15. The workflow now creates
`.pytest-tmp` and `test-results` first. The second attempt was invalid,
because two containers shared one checkout and their pytest temp directories
collided. On GitHub each matrix job has its own checkout. In the third
attempt, each run had its own copy. The current layout passed 190 tests and
the research/ layout passed 192, on both Python versions. Every run had zero
failures, errors or skips and the existing Starlette/AnyIO warning, and every
`/health` check returned `ok`. Logs from all three attempts are in
`outputs/ci-validation/`. No push, merge or PR. Next action: push the branches
with approval so the workflow runs on GitHub, then start `feat/job-queue-db`.

### Repository restructure: experiment code moved to research/ - 2026-12-10

This completes the restructure on `chore/repo-restructure`. The previous
commit, `8af4d54`, moved the documents. This step moved `kaggle/` to
`research/kaggle/`, `scripts/` to `research/scripts/`, and
`configs/accuracy_eval_v1.json` and `configs/six_paper_level2.json` to
`research/configs/`. `research/` is now a Python package, so commands run as
`python -m research.scripts.<name>` and `python -m research.kaggle.<name>`.
The repository no longer has a top-level `kaggle` package that shadows the
PyPI library of the same name. `configs/staging_config.yaml` and
`docs/SOURCE_MANIFEST.json` stay where they were because code reads them by
path. All notebooks, configs and the other unchanged modules are
byte-identical renames.

Code changes follow the move only. Import paths changed in the moved code and
in five test files. The two exporters now archive `research/__init__.py`,
`research/kaggle`, `research/scripts` and `research/configs`. In the CUDA 13
runtime profile, `requirements_file` is now
`research/kaggle/requirements-kaggle-cu130.txt`. `six_paper` resolves the
repository root two levels up.

Packages exported before this move (v2-v4) still archive the runner at
top-level `kaggle/`. `research.scripts.build_recovery_notebook` now detects the
layout from the archive's bootstrap member. For a legacy package, a one-off
check built a synthetic package in `outputs/restructure-validation/scratch/`
and rendered it with both generators. The notebook and cell instructions were
identical to the output of the pre-move generator from `8af4d54`. Two new
regression tests cover the legacy layout and an archive with no bootstrap
module. The committed v2-v4 notebooks were not edited. Both Kaggle guides note
which module paths apply to old and new packages.

Commands, paths and links were updated in README, the current `docs/` files and
the Kaggle guides. `research/README.md` maps old paths to new ones. Validation
used the same Python 3.11.6 CPU environment as the previous entry. The full
offline suite passed 190 tests after the move, then 192 after the two
regression tests were added, in 28.01 s. Both runs had zero failures, errors or
skips and the one existing Starlette/AnyIO warning. Nine moved entry points ran
`--help` successfully. A code archive built from the exporters' file list
contained 88 members and no reports, evidence or annotations. Imported from its
extracted root, `research.kaggle.run_inference`, `environment`, `bootstrap` and
`run_accuracy` all loaded. 103 Python files parse and `git diff --check` is
clean. No live model, GPU, Kaggle run, push, merge or PR. Next action: review
the branch, then start `ci/github-actions`.

### Repository restructure: research record moved to research/ - 2026-12-10

Branch `chore/repo-restructure`, created from `rest-of-the-implementations`
at `915bf13`. The agreed scope was documentation only. Moved 16 dated reports
from `docs/` to `research/reports/`, plus `docs/evidence/`,
`docs/annotations/` and `docs/examples/` to `research/evidence/`,
`research/annotations/` and `research/examples/`. In total, 55 tracked files
moved with `git mv`. Of these, 54 are byte-identical renames. `REVIEW_STATUS.md`
changed only in its relative links. `kaggle/`, `scripts/`, `configs/`, the
service code, the tests and `docs/SOURCE_MANIFEST.json` did not move.
Moving them would change imports, tests and the Kaggle code-package layout,
so that is left for a separate step.

Updated relative links and plain-text paths in the current documents:
README, the remaining `docs/` files and `kaggle/*.md`. Changed the
`scripts.record_tests` default output to `research/evidence/test_results.json`.
This entry log, the moved reports, the evidence JSON and the committed
notebooks keep their original path wording as history.
`research/README.md` maps the original paths to the new ones.

No `.venv` or `.venv-gpu` exists in this clone, and only Python 3.11.6 is
installed. A fresh environment was created in
`outputs/restructure-validation/venv`. It followed the
[clean offline steps](TESTING.md#clean-windows-offline-regression-suite)
but used `py -3.11` instead of 3.13.6, with CPU PyTorch 2.8.0+cpu,
Transformers 4.55.2 and tokenizers 0.21.4. `pip check` passed. The full
offline suite passed 190 tests in 41.21 s before the move and 190 tests in
20.22 s after it. Both runs had zero failures, errors or skips and the one
existing Starlette/AnyIO warning. JUnit files are in
`outputs/restructure-validation/scratch/`. After the move, 102 tracked Python
files parse and `git diff --check` is clean. The only relative Markdown links
that do not resolve point to the ignored local files `data/live/document.pdf`
and `outputs/semantic/attention-v7-page8.png`. Those links were the same before
the move. No push, merge or PR. Next action: review this branch, then start
`ci/github-actions`.

### Checkpoint isolation and clean test reproduction - 2026-12-09

New six-paper checkpoints record the run ID, canonical paper ID, approved
input-manifest digest and source fingerprint. The fingerprint includes external
IDs, provider, selected URL, source version, representation, acquisition status
and the full-document or abstract SHA-256 when available. The run manifest
records the fingerprint and checkpoint payload digest before the checkpoint
is published. Resume validates the authorized prefix and indexed chunk payloads
before updating the manifest. Tests cover foreign runs, conflicting source
metadata, wrong paper IDs, an edited approved manifest, zero-chunk failures and
interruption on either side of checkpoint publication.

The exact [clean offline test commands](TESTING.md#clean-windows-offline-regression-suite)
were exercised in a fresh Windows x64 CPython 3.13.6 virtual environment
with no inherited site packages or decoder overlay. Installed CPU PyTorch
2.8.0+cpu, Transformers 4.55.2, tokenizers 0.21.4, Chroma 1.1.1, FileLock
4.2.4, lm-format-enforcer 0.11.3 and interegular 0.3.3. `pip check` passed.
The focused suite passed 17 tests in 9.58 seconds. The full suite passed 190
tests in 45.98 seconds with zero failures, errors or skips and one existing
Starlette/AnyIO warning. JUnit and pip freeze are in
`outputs/six-paper-clean-validation/scratch/`.

All 13 files from the completed run and its index retained their SHA-256 hashes.
The JSON still validates as six `ExtractedPaper` records, and a fresh process
reopened a byte-for-byte index copy and searched all six papers with persisted
vectors. The index contains 937 normalized 1,024-dimensional vectors.
Resume requires the new checkpoint format. The completed six-paper run remains
available as a verified archive. Branch head remains `9b3a18a` and staging is empty.

### Six-paper JSON and persistent retrieval index - 2026-12-09

Ran the predecessor's exact Level 2 six in order on the V2 feature branch.
`configs/six_paper_level2.json` resolves the six full canonical IDs against
the predecessor's `canonical60.json`. The run used current acquisition,
the pinned cached BGE-M3 revision and bounded local Ollama Qwen2.5:7b.
`scripts.six_paper` checkpoints each paper and supports resuming the run
and reopening the dedicated index in a fresh process.

| Paper ID prefix | Current acquisition | Extraction | Chunks |
| --- | --- | --- | ---: |
| `2009dbb5` | Full text, arXiv `2503.18174v1` PDF | `PARTIAL` | 108 |
| `ef1e4a16` | Full text, OpenAlex-resolved PDF | `EXTRACTION_FAILED` | 165 |
| `0549e2e9` | Full text, Crossref-resolved publisher PDF | `PARTIAL` | 373 |
| `c1e75f6f` | OpenAlex abstract only | `PARTIAL` | 1 |
| `18ded60e` | OpenAlex abstract only | `PARTIAL` | 1 |
| `f3b06a91` | Full text, arXiv `2411.07396v1` PDF | `PARTIAL` | 289 |

The second paper's Ollama request returned HTTP 500 and the local runner log
recorded native exit `0xc0000409`. Its 165 source chunks and failure record
were retained. The five partial results contain 34 returned field values and
zero returned scientific tuples. Independent scientific accuracy is unmeasured.
Publisher PDF versions without a detected version label are null in the manifest.
The first offline suite exposed an abstract-provider labeling defect. Fixed
the fallback source label and resumed the live run from the saved first-paper
checkpoint. Real abstract results and their indexed sources now identify OpenAlex.

The final `outputs/six-paper/level2-current-20261209-01/evidence_results.json`
validates as six ordered `ExtractedPaper` records. Its adjacent `manifest.json`
records source validation, hashes, model and stage outcomes. Fresh-process
verification of `data/six-paper/level2-current-20261209-01/chroma/` confirmed
937 normalized 1024-dimensional vectors, stable chunk payloads and same-paper
retrieval for all six IDs. Returned source references resolve to stored chunks.

```powershell
& '.\.venv-gpu\Scripts\python.exe' -X utf8 -B -u -m scripts.six_paper --run-id level2-current-20261209-01 --device cuda
& '.\.venv-gpu\Scripts\python.exe' -X utf8 -B -u -m scripts.six_paper --run-id level2-current-20261209-01 --device cuda --resume
& '.\.venv-gpu\Scripts\python.exe' -X utf8 -B -u -m scripts.six_paper --run-id level2-current-20261209-01 --device cuda --verify
```

Focused offline suite passed 18 tests. The final full offline suite passed
178 tests in 28.50 seconds with one existing Starlette/AnyIO deprecation
warning. The offline persistence test uses synthetic documents and model
doubles. The real batch and index reopening are recorded separately above.
The current [clean offline test setup](TESTING.md#clean-windows-offline-regression-suite)
replaces the historical decoder overlay and scratch setup.
The branch head remains `9b3a18a`. Runtime artifacts are ignored by Git.

### Teammate publication review - 2026-11-15

Explicit user authorization covers pushing the existing feature branch and
opening a draft PR against main. Inspected clean branch/status/log/origin,
then fetched origin. Feature and main remote heads are 6b3dc71. Local HEAD
50c6764 is 28 commits ahead, including d0ddf1d. Reviewed the 190-file tree and
all 357 outgoing blob versions for publication scope, artifact sizes/types and
common credential patterns. Zero scan matches, binaries or blobs over 1 MB.
Parsed 100 Python files, 45 JSON files and three notebooks without errors.

Preserved the reported 173-test checkpoint with its exact saved evidence.
Executed a separate offline 30-case packaging/recovery/import regression check.
The initial invocation had 27 missing-parent scratch-directory setup errors and
three passes. Created outputs/publication-review, then used the documented
Windows test permissions with a fresh basetemp. Result 30 passed in 26.60s,
one existing dependency warning. Command, scope and limitations are recorded in
docs/REVIEW_STATUS.md. Its cases overlap the historical suite.

Reviewed notebook execution metadata and a downloaded recovery copy with an
extra cell/outputs. External experimental/audited changes require repository
review and testing before integration. Added current review status and explicit
experimental/pending-validation labels to README/Kaggle guides, plus ignore
rules for private inputs, credentials, archives and downloaded assets. Research
implementation and notebook source hashes match 50c6764. Clean Kaggle E2E,
independent scientific validation and production readiness remain pending.

Last completed commit before this documentation checkpoint is 50c6764. Next
action is a focused publication commit, ordinary feature-branch push and draft
PR against main. Historical phase entries below retain their original scope.

### V4 package and exact-cell handoff delivered

After tested code commit d0ddf1d9dff7820712fadab7b7ad920499b00f95, exported
rgpt_9f6d641ee3a6b2d7128c9fae to outputs/kaggle-recovery/offload-package-v4.
Actual manifest SHA:
7fe245a4080fe9b80da79f95741ffcc7a390fe8c38f298a24d59a62812879d3d.
Transport ZIP inference-input-v4.zip contains four JSON files plus exact
code.zip.bin bytes; the canonical manifest still verifies code.zip. New notebook
semantic_inference_recovery_v4.ipynb and KAGGLE_RECOVERY_CELLS.md embed that SHA
and identical replacement code.6 code cells/7 documented Python blocks compile.

Actual v4 local bootstrap smoke with only .bin plus a stale code/ tree passes;
staged bytes/manifest validate and old01/02/partial-env directories survive.
Bootstrap-only debug download correctly lacks result.zip/success. Controlled
v4 import accepts a source-backed proposal and rejects the complete actual
run02 raw response; neither is a new model output. Selected packet is unchanged
except code commit, request matchesv3, runtime adds only explicit environment
profile. Oldv2/v3 inputs/notebooks and original debug02 ZIP are byte-identical.
Full evidence in kaggle_recovery_package.json.173-test suite remains the single
checkpoint; no repeat, no GPU/model run, upload/push/publication. Next action:
preserve remaining historical outputs, then follow exact cells for one private
attempt03 only after READY; import its actual returned result locally.

### Recovery validation complete

One full regression:173 passed,0 failed/skipped,24.61s, one dependency warning.
Complete actual run02 raw/schema and original failed import are reproduced;
new staging, environment guards, pre-weight prompt check, profile/import and
backend regressions pass. Prior targeted41 checks overlap. Download-only checks
confirm all8 Linux/Python3.13 overlay wheels and compatible declared requirements
against the saved base inventory. Linux bnb0.50.2 contains CUDA130 binary; no local
installation, new GPU/model run or clean Kaggle runtime success is claimed.

Full original/v3 archive-to-commit audit:15 byte differences each are CRLF/LF
only, no normalized content drift; runners match byte-for-byte. Source repo
and frozen gate/retrieval/lock/annotation changes remain absent. See
KAGGLE_RECOVERY_REPORT.md and kaggle_recovery_*.json. Tested code checkpoint
precedes a new coherent v4 package and actual-SHA notebook/cell procedure.

### Saved Kaggle artifacts and hosted-fix reconciliation — 2026-11-09

Started clean at d581bcf on feature/evidence-pipeline-integration; no staged or
unstaged changes. Local-only prior schema fix c34420e/d581bcf follows original
packaged87e44b4. No remote assumption/fetch/push or source-repository changes.
Located C:\Users\Praka\Downloads\rgpt-codex-debug-02.zip (23680 bytes, SHA
48819f0182ed641129f5b5714a44dd408aba760704a1ca329b9ee5d39da45065).
Outer/inner CRC, byte-identical duplicate members, manifest sizes/hashes and
original v2 input identity verified. Full1583-byte raw replay yields12 schema
errors across all10 fields; parsed raw equals saved candidates. Original import
returns EXTRACTION_FAILED/remote_inference_not_completed. Actual run02 reports
1776 prompt/349 generated/EOS,88.694906s, Torch2.11.0+cu130/bnb0.50.2. Python
version is not recorded;3.13 is user-reported. Attempt01 artifact is not supplied.

Original/v3 notebooks still used unstaged ZIP and venv/ensurepip; the hosted
workarounds were absent locally. Added integrated verified .bin staging/safe
extraction, a working-directory-only cu130 overlay/profile and recorded dependency/
GPU/NF4 preflight, plus an exact-cell notebook/procedure generator. Runner records
interpreter/active versions and validates prompt budget before weights. Existing
schema/provenance/numerical gate preserved. Official Linux bnb0.50.2 wheel inspected
without installation: libbitsandbytes_cuda130.so present.41 targeted checks passed
before final diagnostic/profile assertions. Final suite/export follows; no live
model, local environment replacement or clean Kaggle runtime validation claimed.

### Validated v3 private export

Validated fix committed as c34420e669eff47f631e62932dd53f4a17c591ce, then
exported rgpt_be863f4321b004cdccc7f102 to outputs/qwen-contract/offload-package-v3.
Manifest SHA f4364f63743f927be904025b3c404045a3fa56a2e89e14e6fa408bbd7e72980f.
Convenience archive: outputs/qwen-contract/inference-input-v3.zip. New unexecuted
notebook: kaggle/semantic_inference_contract_v3.ipynb, with actual retained SHA
and discovered input path. Its configuration/bootstrap passed locally against
a temporary copy of this v3 input; install/GPU/generation cells were not run.

Compared new/old packages: selected packet identical except code commit, original
user evidence message/output schema/runtime identical. All7 captured original v2
input/archive files and the old notebook remain byte-identical. Controlled v3
fixture import returns VERIFIED for the source-backed proposal and FAILED for
the reported metric labels. These are test fixtures, not model predictions.
Exact package/preservation evidence: docs/evidence/qwen_contract_package.json.
No full-suite repeat, inference, remote upload, push or publication. Next action:
run the v3 private notebook once and import its actual result through the local gate.

### Qwen3 structured contract correction — 2026-11-09

User reports a real Kaggle Qwen3-8B generation: 349 tokens/EOS, then schema
failure for metrics=['BLEU score','training cost']. This updates the earlier
remote-not-executed state for the original job, without establishing a verified
result. Full failed artifacts have not been located locally; the exact reported
excerpt is explicitly labeled in a new regression fixture. Original v2 input
files/archive hashes are retained and no old artifact is modified.

Reproduced maxItems and object-type failures. Prompt/schema agree and parser
preserves strings; the HF adapter omitted schema constraints during generation.
Implemented schema-derived prompt/finite grammar, strict token-prefix decoding,
post-validation and contract metadata checks. Existing provenance/numerical gate
is unchanged. 44 targeted checks pass before a lossless prompt-enum compression;
an actual pinned-tokenizer check caught an oversized uncompressed prompt (7365
plus 2048 output >8192) before export. $defs references now deduplicate the
schema, preserving every evidence block/ID. Pinned Qwen tokenizer validation
passes: 3676 prompt tokens plus 2048 output within8192; valid source-ID/empty
fixtures accepted and reported labels rejected at token level. One full suite:
156 passed,0 failed/skipped,47.31s, one dependency warning. Evidence is in
qwen_contract_tests.json and qwen_contract_tokenizer.json. Only tokenizer assets
were downloaded; no weights or GPU/model inference. Fix checkpoint precedes a
separate private package export; no push/publication. Previous commit: 7c5f531.

### Confirmed private-notebook handoff

The user confirmed that no private Kaggle notebook, URL/identifier or mounted
input path exists yet. Remote execution remains NOT EXECUTED. Added an unexecuted
uploadable notebook at kaggle/semantic_inference.ipynb and an exact five-file
upload checklist in kaggle/INFERENCE.md. The notebook discovers the real mounted
input by the retained local manifest SHA; it never invents a dataset slug or
individual mount path. Separate environment setup and one-device T4 execution
reuse the existing pinned runner/package. The original five-file export remains
unchanged at code commit 87e44b4. No semantic/gate/API changes or model runs.
Previous completed documentation checkpoint: 2a437c8. Exact .venv-gpu Python
3.13.6 parsed all 6 code cells and executed configuration/bootstrap against a
temporary copy of the actual prepared package. The discovered fixture mount and
code extraction passed; missing/duplicate matching manifests were rejected.
Recorded docs/evidence/kaggle_notebook_validation.json. Installation, GPU
preflight/generation and download cells were not run. No repeated full suite,
frozen evaluation or inference. Handoff commit follows; next action remains one
private T4 execution followed by trusted local import of its actual result.

### Final artifact and handoff

Delivered current-guard package rgpt_d03e8fa2bfe3dc4baa48c121 from 87e44b4:
outputs/semantic/offload-package-v2 and inference-input-v2.zip. Trusted manifest
SHA ff00931afc4c49ccb7f684dd0674027fb0bfac9178f3cf08797537b6d4f5f3ff.
Earlier development exports/fixture failures are retained, not overwritten.
The current report and guide point to v2; controlled frontend example remains
clearly marked as fixture output. Frozen evaluation equality, source/annotation
preservation and final artifact integrity were checked without another suite or
model run. 144 consolidated and 33 targeted checks are separate. Independent
review and actual Kaggle inference remain pending; all local components are
reviewable, tested and committed. Final documentation commit follows.

### Semantic/offload closeout

All three local engineering deliverables are implemented: tested semantic
benchmark/condition binding, source-backed complete numerical fixture and
versioned private inference export/import with compatible API. Selected 41.8
tuple is machine-verified with 9 spans/7 relations, still needs_human_review.
144-test consolidation and 33 subsequent targeted checks pass separately;
frozen A/B/C/D metrics/rules/hashes equal history. Controlled source/API and
import fixtures pass; no real-model prediction or accuracy result is claimed.

Final artifact outputs/semantic/inference-input-v2.zip contains the versioned
input files and 79-file code archive, 12 selected source blocks/2 bundles; code
commit 87e44b4. Manifest SHA is recorded in SEMANTIC_OFFLOAD_REPORT.md and
semantic_summary.json. All original PDF/weights/indexes/credentials are excluded.
Kaggle is NOT EXECUTED pending a legitimate private GPU session; no connected
notebook was supplied and no expensive local retry occurred. Exact notebook
and CLI commands are in kaggle/INFERENCE.md; frontend example is in docs/examples.

Updated required tracking/contracts/setup docs and concise final report. 94
Python files parse; pip check and frozen equality checks pass. Sources remain
clean, old/global environments and historical experiments/annotations intact.
No push/merge/PR/full 60-paper/paid/public-upload action. Latest code checkpoint
87e44b4; final documentation/evidence commit follows. One next action: execute
the exported job once on a private Kaggle GPU and import its retained result.

### Final ambiguity guard

Reproduced a concrete false resolution when base/big model-size headers merely
appeared in a caption. Restricted direct dataset-column binding to an explicit
named benchmark cue, rather than any matching caption word. Language-condition
binding remains unchanged.33 semantic/package targeted tests pass in3.09s
after the correction; the earlier144-test consolidation is preserved separately.
No full-suite or expensive inference repeat. Final portable artifact will include
this guard. Human review and real Kaggle execution remain pending.

### Consolidated validation and connected fixture

One complete suite:144 passed in7.11s,0 failures/skips, one dependency warning.
Frozen A/B/C/D replay executed once with existing scoring/annotations unchanged;
new results saved separately under outputs/semantic. Exact test evidence is
docs/evidence/semantic_tests.json; pip check passes with the existing4.26.0
jsonschema distribution now declared as a direct lightweight dependency.

The controlled real-PDF API smoke initially used TinyEncoder retrieval, which
missed the table seed and correctly produced no bundle candidate. The fixture
was corrected to replay the preserved actual BGE top50 IDs (no new neural
inference), while retaining a TEST-ONLY encoder and injected selector. It now
returns HTTP200/PARTIAL with the complete41.8/newstest2014/English-to-French
tuple and9 source refs. This is connected verifier behavior, not real-model
extraction or independent accuracy. Both fixture attempts are retained.

Input projection exercised on actual saved retrieval:12 selected source blocks,
2 big-model bundles,~140KB packet rather than the full corpus. All source IDs,
benchmark/condition relations and source coordinates are retained. The final
Kaggle package remains private and NOT EXECUTED pending available GPU access.
Next: commit tested offload/backend milestone, export final package, document
commands/result examples and remaining human review. Previous commitca59d22.

### Portable inference checkpoint

Versioned inputs now include selected source/bundle projections, exact prompt,
output schema, pinned model/quantization/thinking/generation configuration,
original baseline profile, code/document hashes and input-file hashes including
code.zip. Only selected sources are exported, not the432-chunk corpus. Semantic
rows explicitly mentioned in selected result prose receive priority; no expected
values enter queries or ranking rules.

The Kaggle runner validates the retained input SHA, checks one GPU's real free
memory, records completion/tokens/runtime/raw output and emits result.zip.
Local import verifies manifests/model/config/schema/raw-normalized equality,
source authorization and the existing gate; remote verdicts are ignored.
Registered-input API import is implemented. Positive/withheld/ambiguous/failed,
tampering, wrong model/version/IDs and unsafe archive regressions pass.

Connected checkpoint51 tests pass in5.03s; printed-unit case passes separately.
Single consolidated regression:144 passed,0 failed/skipped, one dependency
warning,7.11s. Saved-log diagnosis establishes43.835s startup,24/29 GPU layers,
CPU buffers and1811 scheduled prompt tokens, then3m cancellation. Post-load
phase timings remain unknown; no OOM inference and no new expensive model run.
Next: frozen non-regression replay, controlled source-to-API smoke, final
portable artifact and documentation. Last completed code checkpointca59d22.

## Semantic binding / offload sprint

Started clean at6e5841f on the required branch. Preserved prior parser,
source-ID extraction, historical evaluations and unreviewed annotations.
Implemented semantic_v1 caption/header relation builder with separate literal
benchmark and language condition, explicit relation edges and source ownership
mention. Static language vocabulary is linked to an actual caption phrase;
no expected scientific values or model names in parsing rules. Ambiguous
benchmarks/conditions abstain; geometry/source/range/ownership checks remain.

Minimal real-v7 fixture proposes Transformer(big)/newstest2014/English-to-French/
BLEU41.8 and passes the local gate with all original references. Human-review
artifact and actual page rendering prepared; status needs_human_review, not
independent gold. Source SHA unchanged.35 targeted semantic/source/compatibility
tests pass in3.48s. Initial checks caught missing caption bbox and an invalid
test mutation; both corrected before the passing checkpoint. The legacy
unstructured_table_text and accuracy_v1 paths remain supported.

Ollama saved logs now establish24/29 GPU layers,969.10MiB CPU model buffer,
80MiB CPU KV, model readiness about44s after startup,1811 prompt tokens submitted
and3m request cancellation. No completed prompt/generation timings or OOM
evidence; expensive local inference was not repeated. Next: versioned minimal
offload packages, manifest/schema-checked import and API integration tests.

### Accuracy-first closeout

Current evidence and remaining milestones are in ACCURACY_REPORT.md. Updated
architecture/contracts, frontend integration, research/parser/model ledger,
Kaggle setup and required blocker/decision/trace/evaluation docs. Remote jobs
remain UNEXECUTED; no independent numerical accuracy or product/novelty claim.
The original timed-out API response remains unchanged; current failure
preservation and dataset-scope checks are covered by20 targeted tests.

Final matched export outputs/accuracy/matched-reviewed-scope-package contains
69 allowed code/config files, no PDF/weights/index/environment. Exact messages
equality to the actual request passes, packet SHA recorded in the report.
All12 annotations remain unreviewed. Frozen A/B/C/D metric dictionaries and
annotation/document/chunk/rule hashes equal historical results.83 Python files
parse and ASGI app imports; pip check passed. Both source repositories remain
clean; no old/global environment, dependency lock, legacy gate, frozen fixture
or historical-report changes. No push/merge/PR/full-corpus/paid/public-upload
action. Latest code checkpoint4919678; final documentation/evidence commit follows.

Exactly one next engineering action: implement reviewed benchmark-versus-column
condition mapping and validate one human-reviewed numerical tuple through the
current bundle gate. Independent review and legitimate private remote compute
are explicit required user inputs, not assumed completed work.

### Dataset semantics check

Final source review distinguished printed column scope from dataset identity:
EN-DE/EN-FR cannot silently become the benchmark name. Native bundles now
retain dataset_identity_requires_review when a leaf label is not explicitly
named in the caption; multi-span verification refuses that unresolved case.
Synthetic positive fixtures explicitly name SetA/SetB in the caption. This
is a conservative scientific correction, not a scoring-rule change or a
positive-result tuning step.20 post-fix targeted tests pass in5.21s, including
source semantics, failed-output evidence preservation, replay and lifecycle.
The earlier110-test full-suite result is retained separately; no second full
suite or real-model retry. Table2 dataset/condition mapping is the exact
remaining numerical-verification blocker, alongside independent human review.

### Actual API execution and bounded failure correction

One actual PDF/BGE/Chroma/Qwen ASGI HTTP run on77e1d01 reached the180s model
deadline: HTTP200, EXTRACTION_FAILED/ReadTimeout, no completed response/tokens
or predictions. Total242.672s.15 source-aligned bundles and the balanced
catalog (15 prose anchors/5 bundles) were constructed; prose124/125 delivered.
Fresh collection rgpt_v2_b0336189a9c4f3731774c2bb holds432 normalized1024-D
vectors with ID/metadata/control isolation verified. BGE released before Qwen.
Only3057MiB free before Qwen versus its measured4,270,619,360-byte GPU ownership;
peak global5804MiB, host RAM248,721,408 bytes after timeout. This is observed
resource pressure and a timeout, not a demonstrated CUDA OOM/OpenMP conflict.
No timeout increase, model retry or output-driven tuning.

Confirmed API failure-path defect: completed bundles were only in trace and
omitted from top-level evidence_bundles. Preserved the original failed response;
fixed independently so completed structure survives extraction failures. New
controlled timeout regression plus2 lifecycle tests pass (3 total,4.67s),
separately from the earlier110-test consolidation. No second full suite/model
run. A matched packet export reuses actual query IDs and table links; exact
messages equality with the retained real Qwen request passes. Remote models
can now compare the same input; no public upload or Kaggle execution occurred.

### Remote/replay checkpoint

Local immutable packet exporter, isolated Docling/Qwen3 job entry points and
source-verifier replay are implemented. Private-input path/hash guards and
same-packet verifier tests pass; targeted17 passed in4.70s, then16 passed
in3.91s after sparse-text/status checks. Code-package allowlist validated67
source/config files with no PDF/weight/database/environment; nothing uploaded.
Source packet includes text and must remain private. Candidate dependency
environments and GPU jobs remain unexecuted, not validated installations.

Public status adds VERIFIED/WITHHELD/FAILED/AMBIGUOUS/UNAVAILABLE while retaining
legacy final/status values. Backend returns typed bundle/span references;
selection IDs are authorized by the host, and remote output cannot introduce
a new quote or number. New quoted/free-form and selection routes are separate.
First core checkpoint4c8dfca. Next: consolidated110-test suite, unchanged
four-arm fixture replay and one actual GPU ASGI API run. Research novelty
remains a hypothesis with AxCell/SciREX/TELIN and verification baselines.

Consolidated suite executed once:110 passed,0 failed/skipped, one dependency
deprecation warning,8.85s. New JUnit outputs/accuracy/final-pytest.xml and
docs/evidence/accuracy_tests.json. Frozen A/B/C/D replay executes unchanged;
pip check passes. Next single real GPU API run; no tuning after its output.

## Accuracy-first milestone — 2026-11-07

Started clean at8755bb1 on the required branch; preserved94-test historical
baseline and previous reports. No Kaggle CLI, credential file/environment or
connected GPU runtime is available. No large parser framework installed into
Windows or .venv-gpu. Sole implementation agent.

Implemented typed exact EvidenceSpan/EvidenceBundle, replaceable structural
parser protocol, conservative native multi-header geometry, linked verification
with original-source attestations, document hash/row/column/range/attribution
checks, selection-only model schema and balanced prose/bundle context. Added
compatible API options/statuses and lazy Docling proposal adapter. Defaults
and the legacy single-span route remain supported.

Targeted connected check33 passed in6.96s; next contract/client/lifecycle
checkpoint26 passed in5.33s (both include a dependency deprecation warning).
Physical PDF fixture verifies complete linked tuples and rejects9 mutated
row/header/value/dataset/version/region/delivery/attestation/unit cases.
Actual previously inspected PDF produces15 source-aligned BLEU bundles;
ambiguous scientific-cost products remain unresolved. Result prose124/125 now
survives in the4600-byte source-selection catalog. No independent accuracy
claim:12 annotation proposals remain unreviewed.

Prepared isolated remote parser/model requirements, pinned Qwen3 candidates,
private-input manifest/packet exporter and remote runner. Remote configurations
are UNEXECUTED, not accuracy winners. Literature identifies close overlap with
AxCell/SciREX/TELIN and table-verification benchmarks. Frozen development
comparison protocol: configs/accuracy_eval_v1.json. Next: finish reproducible
remote/replay tests, then one consolidated local suite/fixture replay and real
bounded API run. Last completed commit before this milestone8755bb1.

## Engineering sprint checkpoint — 2026-11-07

Started clean at `18d42f7` on the required branch; local and remote histories
inspected, 10 existing unpushed commits preserved. Earlier runtime/environment
recovery is complete and was not repeated. Sole implementation agent.

Implemented deterministic quote/offset mapping (including ambiguity status),
optional readable-PDF `table_context_v1`, `table_aware_v1` linked retrieval and
atomic context delivery, scored source-preserving adapter records, named local
`bounded` generation and opt-in API request fields. Defaults, five queries,
embedding inputs and legacy scientific gate remain unchanged. A sentence-final
period no longer hides a valid numeric token; extra measurements still require
separate complete tuples. No fuzzy or wrong-ID repair.

Engineering checkpoint: `.venv-gpu/Scripts/python.exe -X utf8 -B -m pytest -p
no:cacheprovider` on quote/table/profile/context/API/pipeline/contract/lifecycle
test files: **38 passed**, one dependency deprecation warning, 6.32s. Initial
quote test had a missing required fixture field; corrected, not a product bug.
Saved actual Qwen predictions replay: returned 1 -> 4 of 9, three recovered,
zero numerical tuples; wrong-ID and incomplete/extra-measurement candidates
remain withheld. Saved-ID table expansion delivers all 12 Table2 source blocks.
These replays are not new model runs or independent accuracy measurements.

Prepared 12 source-backed review proposals with all reviewer/verdict fields
empty. Consolidated `.venv-gpu` suite: **94 passed**, 0 failed/skipped, one
dependency deprecation warning, 7.11s; JUnit `outputs/sprint/final-pytest.xml`.
Frozen A/B/C/D fixture replay executes unchanged: A/B 0 of 1, C/D 1 of 1;
unsupported control withheld. Next: one fresh sequential BGE/Qwen run with
named bounded + table profiles. Last completed
commit before this checkpoint: `18d42f7`.

### Sprint closeout

Implementation committed at `2a03ead`,12 unreviewed source proposals at
`d86fc95`. One final real run completed with real BGE-M3/Qwen, fresh Chroma
`rgpt_v2_2f825358797f56bc0ebb2ff8`,432 unchanged chunks and validated stored
IDs/metadata. All12 Table2 source blocks delivered through parser links from
ordinary source115; union134 ->153, current delivered67 -> table-aware32.
Caption/target-row dense ranks are not improved. Full-rank diagnostics request
432 neighbors then cut at50; historical ANN union has one different member.
Prose124/125 is dropped by the smaller6000-byte context and is recorded as a
remaining delivery loss.

Bounded Qwen stop,3332 prompt/1137 generated tokens,10 candidates all withheld
(7 quote/source mismatches,3 nonliteral values), zero verified numerical
tuples, ABSTAINED, no runtime errors. Wrapper204.433s, BGE encode including
load88.078s, Ollama83.107s. Free VRAM5184MiB before BGE,5159MiB after verified
release,882MiB after Qwen; separate Ollama4,270,619,360 bytes. No OOM/OpenMP
conflict or second model run. This is a negative extraction-quality result,
not an accuracy improvement despite successful table delivery.

Updated required progress/blocker/decision/trace/evaluation docs, environment
commands, architecture/contracts, teammate contract, table inspection and
SPRINT_REPORT.md. Frozen A/B/C/D annotation/corpus hashes, rules and metrics
match recovery; old reports remain intact. Both source repositories remain
clean at original branches/SHAs. No global/old-environment changes, dependency
changes, push/merge/PR/full60-paper run or automatic annotation approval.

Next action: implement and fixture-test opt-in extractive span selection using
validated original offsets, preserving the numerical gate. Independent review
and teammate frontend remain pending milestones, not claimed successes.

Closeout checks:72 Python files parse, ASGI app imports, git diff --check
passes. Scientific gate file, dependency lock, .gitignore, frozen fixtures and
historical evidence have no sprint diff. Exact fixture metric/hash equality
and94-test evidence counts rechecked without rerunning model/tests. Last
completed commit before final documentation/evidence: `d86fc95`.

Started 2026-11-06 (Asia/Calcutta). Sole implementation agent. No push or merge authorized.

## Verified starting state

- Destination: `Prakash-Ravi11/researchgpt-pipeline-V2`, clean integration branch, initial HEAD `6b3dc716eb0a3010efb3757d3ac30fe10cb29bda`.
- Original: local read-only `../researchgpt-pipeline`, `claude-code-verification`, HEAD `2d61f3ca6dbdce959381fb891850ad94b52553af`, clean.
- Teammate: local read-only `../ResearchGPT`, `main`, HEAD `55d399eefed56e2f231cf434c5f0a5677ea615e1`, clean.
- Runtime: `python --version` => Python 3.10.18. Dependencies not yet checked.

| Phase | Status | Next acceptance check |
|---|---|---|
| 0 Source audit | COMPLETE | Source assessment and branch selection recorded |
| 1 Contracts | COMPLETE | Four executed CONTRACT tests pass |
| 2 Evidence pipeline | PARTIAL | Runtime and bounded real-paper E2E recovered; default generation/numerical correctness remain unresolved |
| 3 Backend | COMPLETE | Real server health + explicit failure response, 50 regression checks pass |
| 4 Diagnostics | COMPLETE | Three source defects reproduced/fixed; loss instrumentation and context alternative tested; independent accuracy limited |
| 5 Evaluation | COMPLETE | Four fixture/replay arms executed; real-model accuracy explicitly unmeasured |

## Activity / test record

Initial inspection: `git status --short --branch`, `git remote -v`, `git rev-parse HEAD`, `git branch --all` in all three repositories. Completed successfully; no source writes. Source tests not yet executed. No performance or extraction-accuracy claims established.

Files added: `AGENTS.md` and the eight required tracking documents. Latest previously completed commit: `6b3dc716eb0a3010efb3757d3ac30fe10cb29bda`.

Phase 0 complete: inspected original/teammate implementations, source tests, reports and relevant remote branch snapshots with read-only `git show`/`git for-each-ref`. Modified tracking files and AGENTS.md only. No source evaluation rerun. Latest previously completed commit: initial HEAD above.

Runtime probe: Python 3.10.18; Pydantic 2.12.5, FastAPI 0.116.1, httpx 0.28.1, Chroma 1.1.1, sentence-transformers 5.1.1, PyMuPDF 1.28.2, torch 2.5.1, pytest 8.4.2 installed. rank_bm25 absent. BGE-M3/cross-encoder caches listed (usability not yet tested). Ollama `/api/tags` HTTP 200, qwen2.5:7b present, digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`.

Phase 1 complete: added `shared/{schemas,interfaces}.py`, contract tests, pyproject.toml, .gitignore and .gitattributes; updated CONTRACTS.md. Executed `python -B -m pytest -p no:cacheprovider tests/test_contracts.py -q`: **4 passed**, no mocks. Previous completed commit `55c4021`. No blockers for phase 2.

Phase 2 complete: migrated 16 minimal modules/tests (SOURCE_MANIFEST.json), acquisition/parsing adapters, shared M3/Chroma index, five-query/hybrid retrievers, local/hosted clients, context/prompt, scoped evidence verification and connected service. Added synthetic JATS fixture and connected tests. Current source IDs and provider provenance round-trip through real Chroma. New source-quote/tuple checks reject wrong values, wrong datasets and temporary IDs.

Executed `python -B -m pytest -p no:cacheprovider tests/test_contracts.py tests/test_anchors.py tests/test_pdf_table_cells.py tests/test_pipeline_integration.py -q` outside sandbox => **48 passed in 5.16s**. Synthetic PDF/JATS, real PyMuPDF/Chroma, deterministic encoder/model doubles; no extraction-accuracy claim. Initial sandbox attempts: 41 passed + 2 temp-directory setup errors; a missing basetemp parent then Windows mode-0700 directory denial prevented completion. Unsandboxed test execution resolved environment issue; tests unchanged. Optional rank-bm25==0.2.2 installed successfully into local .venv after sandbox package-index failure. Venv bootstrap ensurepip failed in sandbox; environment reuse is being completed. Previous completed commit `7a75092`.

Phase 3 implementation: one FastAPI app with discover/process/job/health routes, explicit configuration/validation/failure states and bounded process-local jobs. `.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests -q` => **50 passed in 3.90s**, fixture API uses encoder/model doubles but real Chroma. Runtime reuse completed; local rank_bm25 installed. Previous completed commit `b89e4c4`.

Live smoke `.venv/Scripts/python.exe -B -m scripts.smoke_live --model`: S2 metadata 429; arXiv acquired Attention Is All You Need. Identity title similarity 1.0; content validation 39,498 characters / 15 nonempty pages; SHA-256 `bdfaa68d8984f0dc02beaca527b76f207d99b666d31d1da728ee0728182df697`; 432 blocks/chunks, one structured table, repeated parsing yields identical IDs. Torch import then terminated process with duplicate OpenMP runtime (no extraction result). Scoped native-runtime fixes failed twice; stop repair loop, document blocker. Actual Qwen service/model exists but full default-model E2E is unverified.

Real Uvicorn startup and HTTP GET /health and /openapi.json => 200. Initial invalid-document POST exposed Chroma configuration exception; narrow directory/error-path fix implemented. No frontend migrated or browser-rendering claim. Verification story: API request -> acquisition -> parsing -> index/retrieval -> model -> verified schema; first failed real boundary is embedding native import. Continue independent diagnostics/evaluation, not model-accuracy claims.

Phase 3 complete: real Uvicorn on 127.0.0.1:8000 started; GET /health 200; OpenAPI 200; invalid-content POST 200 with ACQUISITION_FAILED and document_not_validated; missing job 404. Final phase regression `.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests -q`: **50 passed**. Fixture HTTP flow is real connected modules with injected model/encoder, not real model E2E. Real paper acquisition/parsing established separately; default embedding blocked as above. Modified API/service/index error paths, tests and smoke script. Previous completed commit `b89e4c4`.

Phase 4 complete within available annotations: acquisition body-length inflation, colspan metric shift and whitespace offset defects reproduced before isolated changes and passing afterwards. Added unknown-aware eight-stage tracing, whole-chunk relationship-preserving revised context, identity-preserving BM25/reranking regression and scoped verification. Actual local model fixture returned malformed provenance IDs; gate rejected all 11 candidates. Added constrained full-ID schema decoding and clearer quotation instructions; follow-up real model is bounded and separate from evaluation. No claims of independently measured real-paper accuracy improvements. Tests `.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests -q --tb=short` => **65 passed in 3.76s** outside sandbox. One sandbox rerun could not read the elevated-installed optional package; unsandboxed suite succeeds. Modified migrated acquire/chunker/represent (only V2), context/verifier/client, diagnostic code/tests and docs. Previous completed commit `da5e973`.

Phase 5 setup: authored synthetic annotations and scoring rules in tests/fixtures/annotations.json, explicit test-only dense encoder and no-model candidate replay; real BM25/Chroma. Scoring and annotations will be committed before first four-arm execution. Other unavailable configurations/resources must be marked explicitly. No 60-paper run.

Phase 5 complete: scoring/annotations frozen in `4e07561` before first run. All A/B/C/D executed with identical synthetic corpus, actual Chroma/BM25, explicit test-only dense encoder and no-model candidate replay. A/B quote delivery 0/1 and earliest loss=context; C/D delivery 1/1, supported tuples 1/1, unsupported control abstained and source references preserved. No hybrid-vs-baseline accuracy gain, general performance gain, real M3/Qwen accuracy or independent real annotation result is claimed. Initial report retained; final report refreshed after section hierarchy metadata changed, with the same annotation hash and rules.

Actual constrained local Qwen follow-up: complete IDs, 498 prompt / 631 generated tokens, 35,247.67 ms, 9 candidates; 5 grounded field excerpts returned and 4 withheld; **zero verified numerical results**. Baseline/follow-up raw outputs and host verdicts are in docs/evidence. No model retry after this diagnostic follow-up.

Final regression command `.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests -q --junitxml=outputs/pytest.xml`: **70 passed in 7.47s**, 0 failed/skipped. `.venv/Scripts/python.exe -B -m scripts.record_tests outputs/pytest.xml` generated per-test categories/mocks/outcomes and exact environment metadata. `scripts.evaluate --output outputs/fixture_evaluation.json` completed all four arms. See EVALUATION.md and TESTING.md. Previous completed commit `4e07561`.

Final documentation/artifacts: README, tested dependency snapshot, TESTING.md, complete source attribution, initial/final fixture reports, both actual model outputs, test results, file inventory and implementation summary. Reclassified phase 2 from its implementation checkpoint COMPLETE to final PARTIAL because actual default embedding remains blocked. All independent work is complete. No source writes, branch changes, global upgrades, push, merge, PR or full 60-paper rerun.

Final closeout checks: 57 Python files parse with AST; ASGI app imports; git diff --check passes. Both read-only source repositories remain clean on their original branches/SHAs. `scripts.smoke_live` rerun without model uses the hash-verified acquired PDF and confirms 432 stable chunks; evidence saved in docs/evidence/real_acquisition_parsing.json. Acquisition/parsing evidence is now saved before native model initialization so a process-level failure cannot erase completed-stage results. Latest previously completed local checkpoint: `c933c69c14f599112cf8b9a4d5586a0adb423d12`. Final documentation/evaluation artifact commit follows.

Recommended next action: create a clean compatible PyTorch/native-library environment and rerun the existing one-paper smoke before expanding evaluation. Independently reviewed tuple annotations and teammate client adaptation follow that check.

## Phase 2 recovery — 2026-11-06

User authorized isolated environment recovery and one actual-paper validation, including GPU memory measurements, sequential model use and fresh Chroma. Starting branch/HEAD verified clean at `12d11040a4b30841440610f0eb388c1d3c6da5bb`. Existing .venv and source repositories remain untouched.

- Task 1 diagnosis: reproduced documented smoke with only its database/project redirected to a fresh output directory; both smoke and isolated torch import exit **3** with OpenMP Error #15. NumPy alone exits 0. Raw logs/commands/DLL hashes in outputs/recovery/legacy-diagnosis-01. No Python traceback exists for the native termination; stderr and exit code captured. This is an import failure before CUDA allocation, not demonstrated OOM.
- New `.venv-gpu` created at the exact requested path with standard CPython 3.13.6, include-system-site-packages=false. `.venv-gpu/` ignored; old .venv preserved. Official torch 2.8.0+cu126 wheel installation in progress. Target dependencies preserve the existing project versions where compatible; final validated freeze pending.
- Initial VRAM: RTX 3050 6GB, driver 581.86, 5,424 MiB free. Separate GPU and Ollama snapshots will precede each model load; BGE references/cache must be released and measured before Qwen inference.

Next action: complete isolated dependency installation, validate native/CUDA imports, then execute real BGE/index/retrieval on a unique fresh one-paper database. No baseline/scoring changes or full 60-paper run.

Recovery implementation checkpoint: two lifecycle tests failed before correction (model owned at extraction and after index failure); both pass after explicit encoder release before Qwen and in failure cleanup. Added a raw-local-response observer; its regression failed before the hook and passed afterwards. Rejection policy/output budget remain unchanged. Existing interpreter `.venv/Scripts/python.exe -B -m pytest -p no:cacheprovider tests -q --junitxml=outputs/recovery/legacy-regression-after-lifecycle.xml`: **73 passed in 4.90s**. This is not recovered-environment validation; the full suite must also run in .venv-gpu. Actual VRAM release verification remains pending real model execution.

The single-stream official CUDA wheel transfer stalled and was interrupted; a range downloader now obtains the same official wheel and will check its SHA-256 against the official index. Non-torch pinned project dependencies install separately in .venv-gpu. No replacement of scientific models or global packages.

### Recovery closeout — 2026-11-07 client date

- Runtime recovery COMPLETE: isolated CPython 3.13.6 / torch 2.8.0+cu126; actual CUDA matrix operation passes, only local torch runtime/stub DLLs loaded. Real GPU BGE-M3 produces 432 x 1024 finite normalized embeddings and performs all five real query embeddings/Chroma similarity searches. IDs, metadata and a separate empty control collection verified in a new database on each attempt.
- Real-paper integration COMPLETE under bounded diagnostic configuration: successful fresh collection `rgpt_v2_13d597623a469d64fce2e90d`; cached hash-verified Attention Is All You Need -> current parsing/chunking -> GPU BGE -> fresh Chroma -> five-query retrieval -> current 2500-word context -> real Qwen -> unchanged verifier -> shared schema. 432 chunks; union 134 retrieved, 67 delivered (one partial), 67 dropped. BGE tokens min/median/p95/max 3/7/101.45/256; none exceed 1024.
- Generation: original 768 and diagnostic 2048 uncapped attempts both finish_reason=length, rejected with explicit EXTRACTION_FAILED and raw traces retained. Unbounded quotation arrays confirmed. Added optional max_candidates_per_field with regression: failed before correction, then passed; uncapped default preserved. Successful diagnostic uses maxItems=1, output=2048, num_ctx=8192, same Qwen/model/queries/verifier. Actual prompt/generated tokens 5471/1849, stop, no runtime errors, PARTIAL structured result.
- Successful wrapper 166.94 seconds; BGE encode including load/measurement 14.467 seconds, Ollama server total 129.323 seconds. PyTorch peak allocated/reserved 2,783,155,200/2,814,377,984 bytes. Model weakref gone before Qwen; remaining allocated/reserved 8,519,680/16,777,216 bytes. Free VRAM 5361 MiB before BGE, 5236 MiB after release, 1054 MiB during Qwen. Separate Ollama size_vram 4,270,619,360 bytes; sampled global GPU peak 4949 MiB. Process peak working set 4.111 GiB. No GPU OOM observed.
- CPU alternative explicitly UNAVAILABLE: only 1.132 GiB host RAM available with Qwen resident in the completed run (0.44 GiB in first attempt), below the 4GB load guard. No CPU success claimed; no unrelated applications closed.
- Scientific validation PARTIAL: actual completed output has 9 candidates, 1 qualitative future_scope returned, 8 withheld, 0 verified numerical tuples. Five numerical mentions include citations/counts; one typed result tuple (28.4 BLEU) withheld at exact quote check. Diagnostic normalization finds five whitespace-altered quotes, two wrong source IDs, one other nonliteral quote. Verifier unchanged; no post-hoc quote repair. Table 2 row values survive text but have no matching structured cells; raw row chunk119 is not retrieved, while abstract16 with both probe values is delivered. Source Table2/prose differ on EN-FR values (41.8/41.0); neither is silently overwritten. Probes are agent-checked, not independent human gold.
- Final recovered interpreter `.venv-gpu/Scripts/python.exe -B -m pytest -p no:cacheprovider tests -q --junitxml=outputs/recovery/recovered-pytest.xml`: **75 passed, 0 failed, 0 skipped, 1 dependency deprecation warning, 4.16s**. New UTF-8 analysis regression failed before fix and passes after explicit UTF-8 reads. All A/B/C/D fixture/replay configurations execute in a separate fresh test DB; annotation SHA and metric dictionaries equal preserved baseline. See docs/evidence/recovery_*.json. Full lock: requirements-gpu.lock, 108 distributions; pip check passes. Latest prior checkpoint `32e1ea4`.

Phase 2 remains PARTIAL overall: runtime and real bounded integration milestones are achieved, but default unbounded 768-token extraction still truncates and independently validated numerical correctness is not established. Do not promote diagnostic settings or claim accuracy gains. Next: independently review a small source-span/tuple set, including Table2/prose scope differences, before changing quotation generation/binding or expanding evaluation.

Final recovery documentation/checks: ENVIRONMENT.md contains the exact isolated setup, official wheel hash, complete lock and measured results; RECOVERY_REPORT.md gives separate runtime/integration/scientific milestones and every actual numerical candidate verdict; RECOVERY_FILES.md inventories 31 recovery files. Updated required blockers/decisions/diagnostic/evaluation/progress docs and stale README status; historical reports preserved. Compact recovery evidence is under docs/evidence; raw requests/responses, source/render/index/resource traces remain ignored under outputs/recovery. 65 Python files pass AST checks, git diff --check passes, pip check passes. Old .venv configuration and both old DLL hashes remain unchanged; both source repositories remain clean at original SHAs. Scientific verifier/parser code has no recovery diff. Qwen digest matches the original baseline. Latest completed code checkpoint: `6fd68b94ab6a0bf5eee1847df3fbcc63b53bf73f`; final documentation/evidence commit follows. No push/merge/PR/global modification/full-corpus run.
