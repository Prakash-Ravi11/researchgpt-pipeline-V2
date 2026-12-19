import { useState, type FormEvent } from 'react'
import { api, errorMessage, RETRIEVAL_OPTIONS, type Paper, type Retrieval } from './api/client'

const THIS_YEAR = new Date().getFullYear()
const MAX_PAPERS = 20 // backend discovery limit

export function DiscoverPanel({ projectId, onQueued }: { projectId: string; onQueued: () => void }) {
  const [query, setQuery] = useState('')
  const [startYear, setStartYear] = useState(2015)
  const [endYear, setEndYear] = useState(Math.min(THIS_YEAR, 2026))
  const [limit, setLimit] = useState(10)
  const [retrieval, setRetrieval] = useState<Retrieval>('five_query')
  const [papers, setPapers] = useState<Paper[]>([])
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState<'search' | 'queue' | null>(null)
  const [message, setMessage] = useState<{ kind: 'error' | 'info'; text: string } | null>(null)

  async function search(event: FormEvent) {
    event.preventDefault()
    setBusy('search'); setMessage(null)
    try {
      const { data, error } = await api.POST('/api/papers/discover', {
        body: { query: query.trim(), limit, start_year: startYear, end_year: endYear },
      })
      if (!data) { setMessage({ kind: 'error', text: errorMessage(error) }); return }
      setPapers(data)
      setSelected(new Set(data.map(p => p.paper_id)))
      if (!data.length) setMessage({ kind: 'info', text: 'No papers found. Try a broader topic or year range.' })
    } catch {
      setMessage({ kind: 'error', text: 'API unreachable' })
    } finally { setBusy(null) }
  }

  async function queue() {
    setBusy('queue'); setMessage(null)
    let queued = 0
    const failures: string[] = []
    for (const paper of papers.filter(p => selected.has(p.paper_id))) {
      try {
        const { data, error } = await api.POST('/api/jobs', { body: { project_id: projectId, paper, retrieval } })
        if (data) queued++
        else failures.push(`${paper.title || paper.paper_id}: ${errorMessage(error)}`)
      } catch { failures.push(`${paper.title || paper.paper_id}: API unreachable`) }
    }
    setBusy(null)
    setMessage(failures.length
      ? { kind: 'error', text: `Queued ${queued}; ${failures.length} failed. ${failures.join(' · ')}` }
      : { kind: 'info', text: `Queued ${queued} papers in "${projectId}".` })
    if (queued) onQueued()
  }

  function toggle(id: string) {
    setSelected(prev => { const next = new Set(prev); if (next.has(id)) next.delete(id); else next.add(id); return next })
  }

  return (
    <section className="card">
      <h2>Find papers</h2>
      <form onSubmit={search} className="grid-form">
        <label className="wide">Topic
          <input value={query} onChange={e => setQuery(e.target.value)} required maxLength={500}
                 placeholder="e.g. retrieval-augmented generation evaluation" />
        </label>
        <label>From year
          <input type="number" value={startYear} min={1900} max={endYear} onChange={e => setStartYear(Number(e.target.value))} />
        </label>
        <label>To year
          <input type="number" value={endYear} min={startYear} max={2100} onChange={e => setEndYear(Number(e.target.value))} />
        </label>
        <label>Paper limit: {limit}
          <input type="range" min={1} max={MAX_PAPERS} value={limit} onChange={e => setLimit(Number(e.target.value))} />
        </label>
        <label>Retrieval strategy
          <select value={retrieval} onChange={e => setRetrieval(e.target.value as Retrieval)}>
            {RETRIEVAL_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        <button type="submit" disabled={busy !== null || !query.trim()}>{busy === 'search' ? 'Searching…' : 'Search'}</button>
      </form>

      {papers.length > 0 && (
        <>
          <table>
            <thead><tr>
              <th><input type="checkbox" aria-label="Select all" checked={selected.size === papers.length}
                         onChange={e => setSelected(e.target.checked ? new Set(papers.map(p => p.paper_id)) : new Set())} /></th>
              <th>Title</th><th>Year</th><th>Venue</th><th>Full text</th>
            </tr></thead>
            <tbody>
              {papers.map(p => (
                <tr key={p.paper_id}>
                  <td><input type="checkbox" checked={selected.has(p.paper_id)} onChange={() => toggle(p.paper_id)}
                             aria-label={`Select ${p.title || p.paper_id}`} /></td>
                  <td>{p.title || p.paper_id}</td>
                  <td>{p.year ?? ''}</td>
                  <td>{p.venue ?? ''}</td>
                  <td>{p.has_full_text ? 'yes' : 'try at processing'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <button onClick={queue} disabled={busy !== null || selected.size === 0}>
            {busy === 'queue' ? 'Queuing…' : `Process ${selected.size} selected with ${retrieval}`}
          </button>
        </>
      )}
      {message && <p className={message.kind} role={message.kind === 'error' ? 'alert' : 'status'}>{message.text}</p>}
    </section>
  )
}
