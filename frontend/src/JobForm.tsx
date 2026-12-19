import { useState, type FormEvent } from 'react'
import { api, errorMessage, fileToBase64, type ProcessRequest } from './api/client'

type IdKind = 'ArXiv' | 'DOI'

export function JobForm({ onSubmitted }: { onSubmitted: (jobId: string) => void }) {
  const [projectId, setProjectId] = useState('default')
  const [idKind, setIdKind] = useState<IdKind>('ArXiv')
  const [identifier, setIdentifier] = useState('')
  const [title, setTitle] = useState('')
  const [retrieval, setRetrieval] = useState<NonNullable<ProcessRequest['retrieval']>>('five_query')
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      // The schema lists paper_id as required, but the backend derives the
      // canonical ID from externalIds (arxiv:/doi:), so it is not sent here.
      const body: ProcessRequest = {
        project_id: projectId.trim(),
        paper: { title: title.trim(), externalIds: { [idKind]: identifier.trim() } } as ProcessRequest['paper'],
        retrieval,
      }
      if (file) {
        body.representation = 'pdf'
        body.document_base64 = await fileToBase64(file)
      }
      const { data, error: apiError } = await api.POST('/api/jobs', { body })
      if (data) onSubmitted(data.job_id)
      else setError(errorMessage(apiError))
    } catch {
      setError('API unreachable')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="card">
      <h2>Process a paper</h2>
      <label>Project <input value={projectId} onChange={e => setProjectId(e.target.value)} required maxLength={200} /></label>
      <label>Identifier
        <span className="row">
          <select value={idKind} onChange={e => setIdKind(e.target.value as IdKind)}>
            <option value="ArXiv">arXiv</option>
            <option value="DOI">DOI</option>
          </select>
          <input value={identifier} onChange={e => setIdentifier(e.target.value)} required
                 placeholder={idKind === 'ArXiv' ? '1706.03762' : '10.1000/xyz123'} />
        </span>
      </label>
      <label>Title <input value={title} onChange={e => setTitle(e.target.value)} placeholder="Used for identity checks" /></label>
      <label>Retrieval
        <select value={retrieval} onChange={e => setRetrieval(e.target.value as typeof retrieval)}>
          <option value="five_query">five_query (default)</option>
          <option value="table_aware_v1">table_aware_v1</option>
          <option value="hybrid">hybrid</option>
        </select>
      </label>
      <label>PDF (optional; otherwise the backend acquires the paper)
        <input type="file" accept="application/pdf" onChange={e => setFile(e.target.files?.[0] ?? null)} />
      </label>
      <button type="submit" disabled={busy}>{busy ? 'Submitting…' : 'Start job'}</button>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  )
}
