import { useState, type ChangeEvent } from 'react'
import { api, errorMessage, kaggleBatchUrl, stepLabel, type Review } from './api/client'

// CANCELLED is shown apart from FAILED: the backend stores a cancelled paper as
// FAILED with error cancelled_by_user, but it is the user's choice, not a failure.
const STATES = ['QUEUED', 'RUNNING', 'WAITING_KAGGLE', 'COMPLETE', 'PARTIAL', 'FAILED', 'CANCELLED'] as const
const STATE_TEXT: Record<string, string> = { WAITING_KAGGLE: 'waiting for Kaggle' }
const stateText = (s: string) => STATE_TEXT[s] ?? s.toLowerCase()
const SKIP_TEXT: Record<string, string> = {
  not_waiting: 'already imported, cancelled or not in this project',
  request_mismatch: 'from a different batch',
  kaggle_error: 'failed on Kaggle (still waiting; run the notebook again)',
  invalid_response: 'unfinished answer (still waiting)',
}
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
  async function importKaggle(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''               // the same file can be chosen again
    if (!file) return
    setBusy(true); setMessage(null)
    try {
      let body
      try { body = JSON.parse(await file.text()) } catch { setMessage(`${file.name} is not a JSON file.`); return }
      const { data, error } = await api.POST('/api/projects/{project_id}/kaggle/results', {
        params: { path: { project_id: review.project_id } }, body,
      })
      if (!data) { setMessage(errorMessage(error)); return }
      const skipped = Object.entries((data.skipped ?? []).reduce<Record<string, number>>(
        (n, s) => ({ ...n, [s.reason]: (n[s.reason] ?? 0) + 1 }), {}))
        .map(([reason, n]) => `${n} skipped: ${SKIP_TEXT[reason] ?? reason}`).join('; ')
      setMessage(`Imported ${data.imported.length} answer(s); those papers are being verified now.${skipped ? ' ' + skipped + '.' : ''}`)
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
        {STATES.map(s => <li key={s} className={`chip chip-${s.toLowerCase()}`}>{stateText(s)} {counts[s]}</li>)}
      </ul>
      {counts.WAITING_KAGGLE > 0 && (
        <div className="kaggle-steps">
          <strong>{counts.WAITING_KAGGLE} paper(s) are prepared and waiting for Kaggle</strong>
          <ol>
            <li><a href={kaggleBatchUrl(review.project_id)} download>Download the Kaggle batch</a> (one file for all waiting papers).</li>
            <li>On Kaggle, create a notebook from <code>deploy/kaggle/ollama_batch.ipynb</code>, turn on a GPU and Internet,
              upload the batch file as a private input, and choose <em>Run All</em>.</li>
            <li>Download <code>rgpt-kaggle-results-….json</code> from the notebook’s Output panel, then
              <label className="file-button"> import it here
                <input type="file" accept=".json,application/json" disabled={busy} onChange={importKaggle} />
              </label>.
            </li>
          </ol>
          <p className="muted">Paper text goes to Kaggle. Quotes are still checked on this computer after import.</p>
        </div>
      )}
      {(counts.FAILED > 0 || counts.CANCELLED > 0) && (
        <div className="cancel-row">
          {counts.FAILED > 0 &&
            <button type="button" disabled={busy} onClick={() => retryFailed(false)}>Retry {counts.FAILED} failed</button>}
          {counts.CANCELLED > 0 &&
            <button type="button" disabled={busy} onClick={() => retryFailed(true)}>Re-queue {counts.CANCELLED} cancelled</button>}
        </div>
      )}
      {counts.QUEUED + counts.WAITING_KAGGLE > 0 && (
        <div className="cancel-row">
          {!confirming
            ? <button type="button" onClick={() => setConfirming(true)}>Cancel {counts.QUEUED + counts.WAITING_KAGGLE} not started</button>
            : <>
                <span>Cancel {counts.QUEUED} queued paper(s){counts.WAITING_KAGGLE > 0 && ` and ${counts.WAITING_KAGGLE} waiting for Kaggle`}? {counts.RUNNING > 0 && 'The running paper will still finish.'}</span>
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
                <span className={`chip chip-${shownStatus(p).toLowerCase()}`}>{stateText(shownStatus(p))}</span>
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
