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
