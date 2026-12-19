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
export type Retrieval = NonNullable<ProcessRequest['retrieval']>

export const RETRIEVAL_OPTIONS: { value: Retrieval; label: string }[] = [
  { value: 'five_query', label: 'five_query (baseline)' },
  { value: 'table_aware_v1', label: 'table_aware_v1' },
  { value: 'hybrid', label: 'hybrid (BM25 + dense)' },
]

export const ACTIVE_JOB_STATES: ReadonlySet<string> = new Set(['QUEUED', 'RUNNING'])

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
