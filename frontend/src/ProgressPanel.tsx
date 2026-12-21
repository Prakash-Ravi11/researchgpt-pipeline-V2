import { useState } from 'react'
import { api, errorMessage, stepLabel, type Review } from './api/client'

// CANCELLED is shown apart from FAILED: the backend stores a cancelled paper as
// FAILED with error cancelled_by_user, but it is the user's choice, not a failure.
const STATES = ['QUEUED', 'RUNNING', 'COMPLETE', 'PARTIAL', 'FAILED', 'CANCELLED'] as const
const CANCELLED_ERROR = 'cancelled_by_user'
const shownStatus = (p: Review['papers'][number]) =>
  p.job_status === 'FAILED' && p.job_error === CANCELLED_ERROR ? 'CANCELLED' : p.job_status

export function ProgressPanel({ review, onChanged }: { review: Review; onChanged: () => void }) {
  const counts = Object.fromEntries(STATES.map(s => [s, review.papers.filter(p => shownStatus(p) === s).length]))
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)

  async function cancelQueued() {
    setBusy(true); setMessage(null)
    try {
      const { data, error } = await api.POST('/api/projects/{project_id}/cancel-queued', {
        params: { path: { project_id: review.project_id } },
      })
      setMessage(data ? `Cancelled ${data.cancelled} queued paper(s).` : errorMessage(error))
      onChanged()
    } catch {
      setMessage('API unreachable')
    } finally { setBusy(false); setConfirming(false) }
  }

  async function retryFailed(cancelled: boolean) {
    setBusy(true); setMessage(null)
    try {
      const { data, error } = await api.POST('/api/projects/{project_id}/retry-failed', {
        params: { path: { project_id: review.project_id }, query: { cancelled } },
      })
      if (!data) { setMessage(errorMessage(error)); return }
      const notes = [
        data.skipped_uploads ? `${data.skipped_uploads} uploaded paper(s) must be uploaded again` : '',
        data.not_queued ? `${data.not_queued} not queued (queue full)` : '',
      ].filter(Boolean).join('; ')
      setMessage(`Queued ${data.job_ids.length} paper(s) again.${notes ? ' ' + notes + '.' : ''}`)
      onChanged()
    } catch {
      setMessage('API unreachable')
    } finally { setBusy(false) }
  }
  const total = review.papers.length
  const done = counts.COMPLETE + counts.PARTIAL + counts.FAILED + counts.CANCELLED
  const percent = total ? Math.round((done / total) * 100) : 0

  return (
    <section className="card">
      <h2>Batch progress</h2>
      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={total} aria-valuenow={done}>
        <div style={{ width: `${percent}%` }} />
      </div>
      <p>{done} of {total} papers finished ({percent}%)</p>
      <ul className="chips">
        {STATES.map(s => <li key={s} className={`chip chip-${s.toLowerCase()}`}>{s.toLowerCase()} {counts[s]}</li>)}
      </ul>
      {(counts.FAILED > 0 || counts.CANCELLED > 0) && (
        <div className="cancel-row">
          {counts.FAILED > 0 &&
            <button type="button" disabled={busy} onClick={() => retryFailed(false)}>Retry {counts.FAILED} failed</button>}
          {counts.CANCELLED > 0 &&
            <button type="button" disabled={busy} onClick={() => retryFailed(true)}>Re-queue {counts.CANCELLED} cancelled</button>}
        </div>
      )}
      {counts.QUEUED > 0 && (
        <div className="cancel-row">
          {!confirming
            ? <button type="button" onClick={() => setConfirming(true)}>Cancel {counts.QUEUED} queued</button>
            : <>
                <span>Cancel {counts.QUEUED} queued paper(s)? {counts.RUNNING > 0 && 'The running paper will still finish.'}</span>
                <button type="button" className="danger" disabled={busy} onClick={cancelQueued}>Yes, cancel them</button>
                <button type="button" disabled={busy} onClick={() => setConfirming(false)}>Keep them</button>
              </>}
        </div>
      )}
      {message && <p className="muted" role="status">{message}</p>}
      <table>
        <thead><tr><th>#</th><th>Paper</th><th>Retrieval</th><th>Job</th><th>Outcome</th></tr></thead>
        <tbody>
          {review.papers.map(p => (
            <tr key={p.job_id}>
              <td>[{p.ref}]</td>
              <td>{p.paper.title || p.paper.paper_id}</td>
              <td>{p.retrieval}</td>
              <td>
                <span className={`chip chip-${shownStatus(p).toLowerCase()}`}>{shownStatus(p).toLowerCase()}</span>
                {stepLabel(p) && <div className="muted step">{stepLabel(p)}</div>}
              </td>
              <td>{p.job_error === CANCELLED_ERROR ? 'cancelled' : p.job_error ?? (p.extraction_status ? `${p.extraction_status} · ${p.acquisition_status}` : '')}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {review.superseded_jobs > 0 && (
        <p className="muted">{review.superseded_jobs} earlier job(s) for the same papers are hidden; the newest run is shown.</p>
      )}
    </section>
  )
}
