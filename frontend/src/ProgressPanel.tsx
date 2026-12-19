import { stepLabel, type Review } from './api/client'

const STATES = ['QUEUED', 'RUNNING', 'COMPLETE', 'PARTIAL', 'FAILED'] as const

export function ProgressPanel({ review }: { review: Review }) {
  const counts = Object.fromEntries(STATES.map(s => [s, review.papers.filter(p => p.job_status === s).length]))
  const total = review.papers.length
  const done = counts.COMPLETE + counts.PARTIAL + counts.FAILED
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
      <table>
        <thead><tr><th>#</th><th>Paper</th><th>Retrieval</th><th>Job</th><th>Outcome</th></tr></thead>
        <tbody>
          {review.papers.map(p => (
            <tr key={p.job_id}>
              <td>[{p.ref}]</td>
              <td>{p.paper.title || p.paper.paper_id}</td>
              <td>{p.retrieval}</td>
              <td>
                <span className={`chip chip-${p.job_status.toLowerCase()}`}>{p.job_status.toLowerCase()}</span>
                {stepLabel(p) && <div className="muted step">{stepLabel(p)}</div>}
              </td>
              <td>{p.job_error ?? (p.extraction_status ? `${p.extraction_status} · ${p.acquisition_status}` : '')}</td>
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
