import { useEffect } from 'react'
import type { ReviewColumn, ReviewPaper } from './api/client'

export function EvidencePanel({ paper, column, fieldLabels, onClose }: {
  paper: ReviewPaper; column: ReviewColumn; fieldLabels: Record<string, string>; onClose: () => void
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <aside className="drawer" role="dialog" aria-modal="true" aria-label={`${column.label} evidence`}>
      <div className="row space-between">
        <h3>{column.label}</h3>
        <button onClick={onClose} aria-label="Close">×</button>
      </div>
      <p className="muted">[{paper.ref}] {paper.citation}</p>
      {column.fields.map(field => {
        const values = paper.fields[field]
        return (
          <section key={field} className="evidence-group">
            <h4>{fieldLabels[field] ?? field}</h4>
            {!values?.length && <p className="muted">Not extracted for this run.</p>}
            {values?.map((v, i) => (
              <article key={i} className={`evidence evidence-${(v.verification_state ?? 'UNAVAILABLE').toLowerCase()}`}>
                <p><strong>{v.verification_state ?? v.status}</strong>{v.abstain_reason && <> · {v.abstain_reason}</>}</p>
                {v.value && <blockquote>{v.value}</blockquote>}
                {v.evidence_span && v.evidence_span !== v.value && <p>Evidence: <q>{v.evidence_span}</q></p>}
                {v.source_refs?.map(ref => (
                  <dl key={ref.chunk_id}>
                    <dt>Page / node</dt><dd>{ref.page_or_node}</dd>
                    <dt>Section</dt><dd>{ref.section ?? '—'}</dd>
                    <dt>Chunk</dt><dd><code>{ref.chunk_id}</code></dd>
                    <dt>Characters</dt><dd>{ref.char_start}–{ref.char_end}</dd>
                    <dt>Source</dt><dd>{ref.source} ({ref.representation})</dd>
                  </dl>
                ))}
              </article>
            ))}
          </section>
        )
      })}
    </aside>
  )
}
