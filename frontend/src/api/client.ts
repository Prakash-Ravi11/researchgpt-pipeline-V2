import createClient from 'openapi-fetch'
import type { components, paths } from './schema'

// Empty base URL means relative paths: the Vite dev proxy in development, or
// a reverse proxy that serves the app and the API from one origin.
export const api = createClient<paths>({
  baseUrl: import.meta.env.VITE_API_BASE_URL ?? '',
})

export type Job = components['schemas']['Job']
export type ProcessRequest = components['schemas']['ProcessRequest']
export type ExtractedPaper = components['schemas']['ExtractedPaper']
export type FieldValue = components['schemas']['FieldValue']

export const TERMINAL_JOB_STATES: ReadonlySet<Job['status']> = new Set(['COMPLETE', 'PARTIAL', 'FAILED'])

/** Human-readable message from a FastAPI error body (422 detail list or string). */
export function errorMessage(error: unknown): string {
  if (error && typeof error === 'object' && 'detail' in error) {
    const detail = (error as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      return detail.map((d: { loc?: unknown[]; msg?: string }) =>
        `${(d.loc ?? []).slice(1).join('.') || 'request'}: ${d.msg ?? 'invalid'}`).join('; ')
    }
  }
  return 'request failed'
}

/** Base64 payload for document_base64, without the data: URL prefix. */
export function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1] ?? '')
    reader.onerror = () => reject(reader.error ?? new Error('could not read file'))
    reader.readAsDataURL(file)
  })
}
