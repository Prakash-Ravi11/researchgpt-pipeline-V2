import createClient from 'openapi-fetch'
import type { components, paths } from './schema'

// Empty base URL means relative paths: the Vite dev proxy in development, or
// a reverse proxy that serves the app and the API from one origin.
export const API_BASE = import.meta.env.VITE_API_BASE_URL ?? ''
export const api = createClient<paths>({ baseUrl: API_BASE })

type Schemas = components['schemas']
export type Job = Schemas['Job']
export type Paper = Schemas['Paper']
export type ProcessRequest = Schemas['ProcessRequest']
export type FieldValue = Schemas['FieldValue']
export type Review = Schemas['Review']
export type ReviewPaper = Schemas['ReviewPaper']
export type ProjectSummary = Schemas['ProjectSummary']
export type ReviewColumn = Schemas['ReviewColumn']
export type CompareResponse = Schemas['CompareResponse']
export type Retrieval = NonNullable<Schemas['CompareRequest']['retrieval']>
export type ExtractionRunner = NonNullable<Schemas['CompareRequest']['extraction_runner']>
export type KaggleImportResponse = Schemas['KaggleImportResponse']
export type AskRequest = Schemas['AskRequest']

export const RUNNER_OPTIONS: { value: ExtractionRunner; label: string }[] = [
  { value: 'local', label: 'This computer (Ollama, slow on CPU)' },
  { value: 'kaggle', label: 'Kaggle GPU (free; you run a notebook)' },
]

/** Prepared here; the model answer comes from the Kaggle notebook. Not polled: it can take hours. */
export const WAITING_KAGGLE = 'WAITING_KAGGLE'

export const RETRIEVAL_OPTIONS: { value: Retrieval; label: string }[] = [
  { value: 'five_query', label: 'five_query (baseline)' },
  { value: 'table_aware_v1', label: 'table_aware_v1' },
  { value: 'hybrid', label: 'hybrid (BM25 + dense)' },
  { value: 'hybrid_v2', label: 'hybrid_v2 (hybrid without reference-list entries, plus linked tables)' },
  { value: 'sections_v1', label: 'sections_v1 (passages chosen per column, from that column\'s sections)' },
  { value: 'sections_rerank_v1', label: 'sections_rerank_v1 (sections_v1, re-sorted by a reranker model; slower)' },
]

export const ACTIVE_JOB_STATES: ReadonlySet<string> = new Set(['QUEUED', 'RUNNING'])

export function kaggleBatchUrl(projectId: string): string {
  return `${API_BASE}/api/projects/${encodeURIComponent(projectId)}/kaggle/batch`
}

export function reviewDownloadUrl(projectId: string, format: 'docx' | 'md'): string {
  return `${API_BASE}/api/projects/${encodeURIComponent(projectId)}/review/download?format=${format}`
}

/** Human-readable message from a FastAPI error body (422 detail list or string). */
export function errorMessage(error: unknown): string {
  if (error && typeof error === 'object' && 'detail' in error) {
    const detail = (error as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (detail && typeof detail === 'object' && 'message' in detail) return String((detail as { message: unknown }).message)
    if (Array.isArray(detail)) {
      return detail.map((d: { loc?: unknown[]; msg?: string }) =>
        `${(d.loc ?? []).slice(1).join('.') || 'request'}: ${d.msg ?? 'invalid'}`).join('; ')
    }
  }
  return 'request failed'
}

/** Only values the evidence gate returned and verified are shown as findings. */
export function verifiedValues(values: FieldValue[] | undefined): FieldValue[] {
  return (values ?? []).filter(v => v.final === 'RETURNED' && v.status === 'VERIFIED' && v.value)
}

export function columnValues(paper: ReviewPaper, column: ReviewColumn): FieldValue[] {
  return column.fields.flatMap(f => verifiedValues(paper.fields[f]))
}

export const CELL_TEXT: Record<string, string> = {
  no_evidence: 'no verified evidence',
  not_in_field_set: 'not extracted for this run',
  not_extracted: 'not extracted',
  pending: '…',
  reasking: 'asking Qwen again…',
}

// Pipeline steps in the order the backend reports them (pipeline.service.PIPELINE_STEPS).
const STEPS: [string, string][] = [
  ['acquisition', 'Downloading the paper'],
  ['parsing', 'Reading and splitting the text'],
  ['indexing', 'Embedding passages (BGE-M3)'],
  ['retrieval', 'Finding relevant passages'],
  ['context', 'Building the evidence context'],
  ['extraction', 'Extracting with Qwen (slowest step)'],
  ['verification', 'Verifying quotations'],
]

function minutesSince(iso: string | null | undefined, now: number): string {
  if (!iso) return ''
  const minutes = Math.floor((now - new Date(iso).getTime()) / 60000)
  return minutes < 1 ? 'under a minute' : `${minutes} min`
}

/** "Step 6 of 7 · Extracting with Qwen (slowest step) · 4 min" for a running paper, else null. */
export function stepLabel(p: ReviewPaper, now: number = Date.now()): string | null {
  if (p.job_status !== 'RUNNING') return null
  const index = STEPS.findIndex(([key]) => key === p.job_stage)
  const elapsed = minutesSince(p.job_stage_at ?? p.job_started_at, now)
  if (index < 0) return `Starting${elapsed ? ` · ${elapsed}` : ''}`
  return `Step ${index + 1} of ${STEPS.length} · ${STEPS[index][1]}${elapsed ? ` · ${elapsed}` : ''}`
}

/** True while the paper's run or a re-ask of some of its fields is queued or running. */
export function isActive(p: ReviewPaper): boolean {
  return ACTIVE_JOB_STATES.has(p.job_status) || (p.reask_status != null && ACTIVE_JOB_STATES.has(p.reask_status))
}

/** "Asking Qwen again (Features) · Extracting with Qwen (slowest step)" while a re-ask runs, else null. */
export function reaskLabel(p: ReviewPaper, fieldLabels: Record<string, string>): string | null {
  if (p.reask_status == null) return null
  const names = (p.reask_fields ?? []).map(f => fieldLabels[f] ?? f).join(', ')
  if (p.reask_status === WAITING_KAGGLE) return `Asking Qwen again (${names}) · waiting for Kaggle`
  if (!ACTIVE_JOB_STATES.has(p.reask_status)) return null
  if (p.reask_status === 'QUEUED') return `Asking Qwen again (${names}) · queued`
  const step = STEPS.find(([key]) => key === p.reask_stage)
  return `Asking Qwen again (${names})${step ? ` · ${step[1]}` : ''}`
}

/** Fields of a column with no verified value, i.e. the ones that can be asked again. */
export function unverifiedFields(p: ReviewPaper, column: ReviewColumn): string[] {
  return column.fields.filter(f => verifiedValues(p.fields[f]).length === 0)
}

/** Why a column has no verified value, in words: the first specific reason among its fields. */
export function withheldReason(p: ReviewPaper, column: ReviewColumn, labels: Record<string, string>): string | null {
  const reasons = column.fields.flatMap(f => (p.fields[f] ?? []).map(v => v.abstain_reason).filter((r): r is string => !!r))
  const reason = reasons.find(r => r !== 'missing_evidence') ?? reasons[0]
  return reason ? (labels[reason] ?? reason.replace(/_/g, ' ')) : null
}
