import { useState } from 'react'
import { CELL_TEXT, columnValues, reviewDownloadUrl, stepLabel, type Review, type ReviewColumn, type ReviewPaper } from './api/client'
import { EvidencePanel } from './EvidencePanel'
import { readable } from './readable'
import { ReverifyBar } from './ReverifyBar'

export function ReviewTable({ review, onChanged }: { review: Review; onChanged: () => void }) {
  const [open, setOpen] = useState<{ paper: ReviewPaper; column: ReviewColumn } | null>(null)

  return (
    <section className="card">
      <div className="row space-between">
        <h2>Comparison{review.topic ? `: ${review.topic}` : ''}</h2>
        <div className="row">
          <a className="button" href={reviewDownloadUrl(review.project_id, 'docx')} download>Download Word</a>
          <a className="button" href={reviewDownloadUrl(review.project_id, 'md')} download>Download Markdown</a>
        </div>
      </div>
      <p className="muted">Cells show verbatim, verified quotations from each paper. Click a cell for its evidence and source location.</p>
      <ReverifyBar review={review} onChanged={onChanged} />
      <div className="table-scroll">
        <table className="review">
          <thead>
            <tr>
              <th className="sticky">Paper</th>
              {review.columns.map(c => <th key={c.key}>{c.label}</th>)}
            </tr>
          </thead>
          <tbody>
            {review.papers.map(p => (
              <tr key={p.job_id}>
                <th className="sticky" scope="row">
                  [{p.ref}] {p.paper.title || p.paper.paper_id}
                  <div className="muted">{stepLabel(p) ?? p.job_status.toLowerCase()}</div>
                </th>
                {review.columns.map(c => c.key === 'journal'
                  ? <td key={c.key}><JournalCell paper={p} /></td>
                  : <td key={c.key}><EvidenceCell paper={p} column={c} onOpen={() => setOpen({ paper: p, column: c })} /></td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {open && <EvidencePanel paper={open.paper} column={open.column} fieldLabels={review.field_labels}
                              onClose={() => setOpen(null)} />}
    </section>
  )
}

function JournalCell({ paper }: { paper: ReviewPaper }) {
  return (
    <div className="journal">
      <div>{paper.paper.venue || <span className="muted">venue unknown</span>}</div>
      <div>{paper.paper.year ?? 'n.d.'}</div>
      {paper.doi
        ? <a href={`https://doi.org/${paper.doi}`} target="_blank" rel="noreferrer">DOI {paper.doi}</a>
        : <span className="muted">no DOI</span>}
      {paper.citation_count != null && <div>cited by {paper.citation_count}</div>}
      <div className="muted citation">{paper.citation}</div>
    </div>
  )
}

function EvidenceCell({ paper, column, onOpen }: { paper: ReviewPaper; column: ReviewColumn; onOpen: () => void }) {
  const state = paper.cell_states?.[column.key] ?? 'pending'
  const values = columnValues(paper, column)
  if (state === 'not_extracted' || state === 'pending') return <span className="muted">{CELL_TEXT[state]}</span>
  return (
    <button className="cell" onClick={onOpen} aria-label={`${column.label} evidence for paper ${paper.ref}`}>
      {values.length
        ? <>{truncate(readable(values[0].value ?? ''), 180)}{values.length > 1 && <span className="muted"> +{values.length - 1} more</span>}</>
        : <em className="muted">{CELL_TEXT[state]}</em>}
    </button>
  )
}

function truncate(text: string, max: number): string {
  return text.length > max ? text.slice(0, max - 1) + '…' : text
}
