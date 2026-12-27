# Teammate retrieval and backend contract

## Semantic-v1 and returned inference packages

Use representation_profile=semantic_v1 with context_mode=relationship_v1,
extraction_mode=selection_v1 and the existing bounded/retrieval settings. The
bundle's semantic object distinguishes benchmark, condition, condition_label,
metric and nullable unit; relations and spans support citation navigation.
Returned scientific_tuple.dataset is a compatibility alias of benchmark, not
the language code. review_status remains needs_human_review until human review.

For remote generation, register the original package using research.scripts.inference_package
register. POST /api/inference/import with project_id, package_id and base64
result.zip. Unknown registered input returns404; malformed archives return422;
integrity/schema/config failures return explicit EXTRACTION_FAILED with FAILED
fields; valid proposals reach the local gate and may be VERIFIED, WITHHELD,
AMBIGUOUS or UNAVAILABLE. The raw upload is retained separately. Existing
/api/jobs polling remains available for local jobs; remote reported completion
is in trace.remote_execution_metadata and is not a trusted verification verdict.

The realistic controlled response example is research/examples/semantic_import_response.json:
one accepted41.8 tuple plus a withheld numerical prose selection. It is explicitly
fixture output with unmeasured counters, not a successful Kaggle run. Render only
returned findings as machine-verified and show human-review state separately.

## Accuracy-v1 request and evidence navigation

Existing discover/process/jobs endpoints and port8000 remain unchanged. For
the new local path, add these fields to the existing paper/project/upload:

```json
{
  "representation_profile": "accuracy_v1",
  "retrieval": "table_aware_v1",
  "context_mode": "relationship_v1",
  "generation_profile": "bounded",
  "extraction_mode": "selection_v1"
}
```

selection_v1 and relationship_v1 must be selected together (otherwise422).
Native structured sources and readable PDF fallback remain supported. Retrieval
is configurable; hybrid keeps canonical IDs/RRF scores and optional injected
reranker. Read-only teammate inspection confirms its config-bound cross-encoder,
prefix merge and synthetic IDs still need this adapter, not a whole-app import.

`hybrid_v2` is opt-in. It runs the same RRF fusion after excluding bibliography
entries and fragments under four words (table-linked chunks are never
excluded), then adds linked table parts next to each selected table seed in
source order. The trace records every exclusion in `retrieval_exclusions`
(`bibliography_entry` or `short_fragment`) and every added part in
`retrieval_expansion`. `hybrid` (`hybrid_rrf_v1`) is unchanged. See
`research/evidence/retrieval_comparison_v2.json` for the measured comparison.

Process response includes evidence_bundles. Each bundle has source-alignment
and human-review states, parser/version/document hash and linked spans. Navigate
each span using reference.paper_id/chunk_id/block_id/page_or_node and original
character range; use bbox for PDF highlighting. Do not reinterpret block boxes
as exact character boxes. Bundle row/column positions are parser positions;
source refs and native boxes identify the actual row/header/cell.

Only final RETURNED/status VERIFIED findings are displayed as machine-verified.
Show review_status=needs_human_review separately; it is not human approval.
verification_state distinguishes WITHHELD, AMBIGUOUS, UNAVAILABLE and FAILED;
acquisition_status independently distinguishes missing full text. Withheld
proposals and SOURCE_ALIGNED bundles are review material, not accepted findings.
scientific_tuple may have null unit/setting: do not infer absent conditions or
expand EN-DE/EN-FR aliases silently. All supporting refs must remain navigable.

For progress, POST /api/jobs and poll /api/jobs/{id}; QUEUED/RUNNING are coarse
process states, not invented per-stage completion percentages. Terminal results
contain stage timings/status/errors. Jobs persist in SQLite and survive
restarts. QUEUED jobs resume. A job interrupted while RUNNING becomes FAILED
with error `interrupted_by_restart`. GET /api/jobs lists jobs by project_id or
status, without results. Authentication, deployment and the actual frontend
migration remain teammate work.
The executed fixture tests demonstrate verified multi-span results, wrong
source/version rejection and compatible API serialization. Real API results
are separately recorded in research/reports/ACCURACY_REPORT.md; no frontend integration claimed.

The implementation is operational through the existing FastAPI process/job
routes and the fixture HTTP flow. No teammate frontend migration is included.
Use the isolated `.venv-gpu` interpreter; dependencies and BGE-M3 are unchanged.

An opt-in local request uses the existing paper/project/upload fields plus:

```json
{
  "project_id": "a-new-review-project",
  "paper": {"paper_id": "arxiv:1706.03762", "title": "Attention Is All You Need"},
  "generation_profile": "bounded",
  "representation_profile": "table_context_v1",
  "retrieval": "table_aware_v1",
  "context_mode": "table_aware_v1"
}
```

POST to `/api/papers/process`, or POST `/api/jobs` and poll
`/api/jobs/{job_id}`. Supply `document_base64` and `representation:"pdf"` for
an upload. Network acquisition still depends on the source provider. No new
service, endpoint, auth system or frontend dependency is required. Defaults
remain five_query/current/baseline/default. `bounded` is local Ollama only;
hosted requests cannot silently substitute another generation policy.

`shared.schemas.RetrievalHit` is the executable retriever boundary:

| Field | Meaning |
|---|---|
| chunk | Complete shared Chunk; canonical paper/chunk/block IDs and original text |
| rank | Order returned by the adapter, starting at 1 |
| score, score_kind | Cosine similarity, RRF, or null/unscored_link; never mix scales |
| strategy | five_query, hybrid, hybrid_v2, or table_link_expansion_v1 |
| query | Query responsible for the best observed dense score, when applicable |

`pipeline.retrieval.retrievers.scored_records` converts returned chunks and
observed query traces into this contract without changing text or IDs.
Source metadata includes representation, source, page/node, section/path,
offset basis and ranges. Optional PDF metadata includes `source_bbox`,
`source_words` (native block/line/word IDs and PDF-point boxes), `table_id`,
`table_representation`, and `table_context.parts`. These survive Chroma JSON
round trips and SourceReference projection. Native block boxes may enclose
more than a split chunk: do not display them as exact cell/character boxes.

Five-query union order is source order, so its returned rank is **not** a dense
query rank. Dense union scores are the best observed similarity across the
unchanged five queries. Per-query ranks/distances/scores are separately exposed
in `trace.retrieval_queries`. Hybrid scores are RRF before optional reranking;
its returned rank follows the reranker when injected. Reranking is optional and
has no real-model accuracy validation. The existing rank-bm25 adapter is tested;
teammate code using `bm25_N` IDs or prefix-based deduplication must translate to
canonical source IDs before this boundary. Do not replace BGE-M3 with BGE-base.

`trace.retrieval_records` contains score/strategy/rank plus source references;
`trace.retrieval_expansion` identifies linked additions. Expanded rows do not
receive invented retrieval scores. `trace.context` reports delivered, partial,
dropped IDs, budget units and reasons. Proxy byte budgets are not actual model
tokens; actual usage comes from `trace.model`.

Table-context representation is additive and versioned. Baseline text,
offsets, block/chunk IDs and embedding input strings remain unchanged. Only
tables already reached through ordinary dense retrieval are expanded; all
linked caption/header/row chunks fit together or the whole group is withheld
from table-aware context. Unsupported layouts retain raw text. Table 2's
`unstructured_table_text` does not authorize cell binding or numerical tuples.

Only FieldValues with `final:"RETURNED"`, `status:"VERIFIED"`, explicit
evidence and valid source references are findings. Display `ABSTAINED`,
`AMBIGUOUS`, `MISSING` and `FAILED` as distinct states, together with acquisition
status and abstention/error reasons. `AMBIGUOUS` still has final ABSTAINED.
Never promote a withheld value or an annotation-queue proposal into a finding.
Quotes returned by the resolver are exact original source slices; proposed
model wording is retained separately. Wrong IDs are never remapped.

Validated integration: real parsing/Chroma/BM25 modules and deterministic
test-only encoder/LLM in HTTP tests, plus a separately recorded actual GPU
paper run. Remaining teammate work is client mapping, citation rendering,
uppercase job/status handling and durable/authenticated deployment if needed.
