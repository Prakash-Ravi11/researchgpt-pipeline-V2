import { useState } from 'react'
import { api, errorMessage, isActive, unverifiedFields, type ReviewColumn, type ReviewPaper } from './api/client'

const FINISHED = new Set(['COMPLETE', 'PARTIAL'])
const OUTCOME_TEXT: Record<string, string> = {
  verified: 'now verified',
  still_unverified: 'still not verified; the earlier result is kept',
  model_call_failed: 'Qwen did not answer (for example a timeout); the earlier result is kept',
  invalid_model_output: "Qwen's answer was malformed; the earlier result is kept",
  indexed_text_changed: "the paper's indexed text changed; run the paper again instead",
}

/**
 * Asks Qwen again for the column's unverified fields, with passages chosen for
 * those fields and the reason the last answer was rejected. The table keeps the
 * current result until it finishes; a field changes only if its new answer verifies.
 */
export function AskAgain({ projectId, paper, column, fieldLabels, onChanged }: {
  projectId: string; paper: ReviewPaper; column: ReviewColumn; fieldLabels: Record<string, string>; onChanged: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const fields = unverifiedFields(paper, column)
  const names = (fs: string[]) => fs.map(f => fieldLabels[f] ?? f).join(', ')
  const outcome = paper.reask_outcome
  const last = typeof outcome === 'string'
    ? `Last ask-again: ${OUTCOME_TEXT[outcome] ?? outcome}.`
    : outcome && column.fields.some(f => f in outcome)
      ? `Last ask-again: ${column.fields.filter(f => f in outcome).map(f => `${fieldLabels[f] ?? f} ${OUTCOME_TEXT[outcome[f]] ?? outcome[f]}`).join('; ')}.`
      : null

  async function ask() {
    setBusy(true); setMessage(null)
    try {
      const { data, error } = await api.POST('/api/projects/{project_id}/reask', {
        params: { path: { project_id: projectId } },
        body: { paper_id: paper.paper.paper_id, fields },
      })
      setMessage(data ? 'Queued. The current result stays until Qwen answers (about 1-7 min on CPU; keep the laptop awake).'
                      : errorMessage(error))
      if (data) onChanged()
    } catch {
      setMessage('API unreachable')
    } finally { setBusy(false) }
  }

  const reasking = paper.reask_status != null && ['QUEUED', 'RUNNING', 'WAITING_KAGGLE'].includes(paper.reask_status)
  if (!fields.length && !last) return null
  return (
    <div className="ask-again">
      {last && <p className="muted">{last}</p>}
      {reasking
        ? <p className="muted">Asking Qwen again for {names(paper.reask_fields ?? [])}
            {paper.reask_status === 'WAITING_KAGGLE' ? ' · waiting for Kaggle (see the Progress tab)' : '…'}</p>
        : fields.length > 0 && FINISHED.has(paper.job_status) && !isActive(paper) && (
          <button onClick={ask} disabled={busy}
                  title="New Qwen call for these fields only, with passages chosen for them and the reason the last answer was rejected">
            {busy ? 'Queuing…' : `Ask Qwen again: ${names(fields)}`}
          </button>
        )}
      {message && <p className="muted">{message}</p>}
    </div>
  )
}
