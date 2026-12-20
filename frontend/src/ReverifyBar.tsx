import { useState } from 'react'
import { api, errorMessage, type Review } from './api/client'
import type { components } from './api/schema'

type Result = components['schemas']['ReverifyResponse']

/**
 * Re-checks finished papers' saved Qwen answers with hyphen-aware quote matching,
 * ignoring "Table 1"-style reference numbers when spotting measurements, and finding
 * word-for-word quotes cited to the wrong passage or crossing two passages (no model call). Papers extracted before answers were saved can be re-run.
 */
export function ReverifyBar({ review, onChanged }: { review: Review; onChanged: () => void }) {
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  async function run(rerunLegacy: boolean) {
    setBusy(true); setMessage(null)
    try {
      const { data, error } = await api.POST('/api/projects/{project_id}/reverify', {
        params: { path: { project_id: review.project_id } },
        body: { quote_matching: 'quote_relocation_v1', rerun_legacy: rerunLegacy },
      })
      if (!data) { setMessage(errorMessage(error)); return }
      setResult(data)
      const parts = []
      if (data.reverified_job_ids.length) {
        parts.push(`Re-verified ${data.reverified_job_ids.length} paper(s): verified cells ${data.cells_before} → ${data.cells_after}.`)
      }
      if (data.unchanged) parts.push(`${data.unchanged} already used this rule.`)
      if (rerunLegacy && data.rerun_job_ids?.length) parts.push(`Queued ${data.rerun_job_ids.length} paper(s) for a new Qwen run.`)
      else if (data.needs_rerun) parts.push(`${data.needs_rerun} older paper(s) have no saved answers and need a new Qwen run.`)
      if (data.skipped?.length) parts.push(`Skipped ${data.skipped.length}: ${data.skipped.map(s => String(s.reason)).join(', ')}.`)
      setMessage(parts.join(' ') || 'Nothing to re-verify yet: no finished papers.')
      onChanged()
    } catch {
      setMessage('API unreachable')
    } finally { setBusy(false) }
  }

  return (
    <div className="reverify">
      <div className="row">
        <button type="button" disabled={busy} onClick={() => run(false)}
                title="Check the saved answers again, joining words split by a hyphen at a PDF line break. No new Qwen run.">
          {busy ? 'Working…' : 'Re-verify quotes'}
        </button>
        {!!result?.needs_rerun && !result.rerun_job_ids?.length && (
          <button type="button" disabled={busy} onClick={() => run(true)}>
            Re-run {result.needs_rerun} older paper(s) with Qwen (about 15 min each on CPU)
          </button>
        )}
      </div>
      {message && <p className="muted" role="status">{message}</p>}
    </div>
  )
}
