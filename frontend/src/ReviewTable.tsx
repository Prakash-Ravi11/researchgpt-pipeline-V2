import { useState } from 'react'
import { reviewDownloadUrl, verifiedValues, wasExtracted, type Review, type ReviewPaper } from './api/client'
import { EvidencePanel } from './EvidencePanel'

export function ReviewTable({ review }: { review: Review }) {
  const [open, setOpen] = useState<{ paper: ReviewPaper; field: string } | null>(null)

  return (
    <section className="card">
      <div className="row space-between">
        <h2>Literature review</h2>
        <div className="row">
          <a className="button" href={reviewDownloadUrl(review.project_id, 'docx')} download>Download Word</a>
          <a className="button" href={reviewDownloadUrl(review.project_id, 'md')} download>Download Markdown</a>
        </div>
      </div>
      <p className="muted">Cells show verbatim, verified quotations. Click a cell for its evidence and source location.</p>
      <div className="table-scroll">
        <table className="review">
          <thead>
            <tr>
              <th className="sticky">Paper</th>
              {review.fields.map(f => <th key={f}>{review.field_labels[f] ?? f}</th>)}
            </tr>
          </thead>
          <tbody>
            {review.papers.map(p => (
              <tr key={p.job_id}>
                <th className="sticky" scope="row">
                  [{p.ref}] {p.paper.title || p.paper.paper_id}
                  <div className="muted">{p.paper.year ?? 'n.d.'} · {p.job_status.toLowerCase()}</div>
                </th>
                {review.fields.map(f => {
                  const values = verifiedValues(p.fields[f])
                  const all = p.fields[f] ?? []
                  return (
                    <td key={f}>
                      {!wasExtracted(p) ? (
                        <span className="muted">{p.job_status === 'QUEUED' || p.job_status === 'RUNNING' ? '…' : 'not extracted'}</span>
                      ) : all.length || values.length ? (
                        <button className="cell" onClick={() => setOpen({ paper: p, field: f })}
                                aria-label={`${review.field_labels[f]} evidence for paper ${p.ref}`}>
                          {values.length
                            ? <>{truncate(values[0].value ?? '', 160)}{values.length > 1 && <span className="muted"> +{values.length - 1} more</span>}</>
                            : <em className="muted">no verified evidence</em>}
                        </button>
                      ) : <span className="muted">{p.job_status === 'QUEUED' || p.job_status === 'RUNNING' ? '…' : '—'}</span>}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {open && <EvidencePanel paper={open.paper} field={open.field} label={review.field_labels[open.field] ?? open.field}
                              onClose={() => setOpen(null)} />}
    </section>
  )
}

function truncate(text: string, max: number): string {
  return text.length > max ? text.slice(0, max - 1) + '…' : text
}
