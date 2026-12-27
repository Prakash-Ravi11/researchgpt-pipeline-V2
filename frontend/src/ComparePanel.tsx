import { useState, type FormEvent } from 'react'
import { api, errorMessage, RETRIEVAL_OPTIONS, RUNNER_OPTIONS, type CompareResponse, type ExtractionRunner,
  type Retrieval } from './api/client'

const THIS_YEAR = new Date().getFullYear()
const MAX_PAPERS = 20 // backend limit

type Selection = { relevance_score?: number; full_text_likely?: boolean; source?: string }
const SOURCE_NAMES: Record<string, string> = { arxiv: 'arXiv', openalex: 'OpenAlex', semantic_scholar: 'Semantic Scholar' }

export function ComparePanel({ projectId, onQueued, onSearching }: {
  projectId: string; onQueued: () => void; onSearching: (topic: string | null) => void
}) {
  const [query, setQuery] = useState('')
  const [startYear, setStartYear] = useState(2015)
  const [endYear, setEndYear] = useState(Math.min(THIS_YEAR, 2026))
  const [limit, setLimit] = useState(10)
  const [retrieval, setRetrieval] = useState<Retrieval>('five_query')
  const [runner, setRunner] = useState<ExtractionRunner>('local')
  const [busy, setBusy] = useState(false)
  // Kept with the project it was made for: the panel stays mounted across tabs and project switches.
  const [outcome, setOutcome] = useState<{ projectId: string; data: CompareResponse; runner: ExtractionRunner } | null>(null)
  const result = outcome?.projectId === projectId ? outcome.data : null
  const [error, setError] = useState<string | null>(null)

  async function compare(event: FormEvent) {
    event.preventDefault()
    setBusy(true); setError(null); setOutcome(null)
    onSearching(query.trim())
    try {
      const { data, error: apiError } = await api.POST('/api/projects/{project_id}/compare', {
        params: { path: { project_id: projectId } },
        body: { query: query.trim(), limit, start_year: startYear, end_year: endYear, retrieval,
                extraction_runner: runner },
      })
      if (!data) { setError(errorMessage(apiError)); return }
      setOutcome({ projectId, data, runner })
      if (data.job_ids.length) onQueued()
    } catch {
      setError('API unreachable')
    } finally { setBusy(false); onSearching(null) }
  }

  return (
    <section className="card">
      <h2>Search and compare</h2>
      <p className="muted">
        Finds the most relevant base papers for the topic (keyword search, then ranking by abstract similarity,
        open full text preferred), extracts each one and builds the comparison table.
      </p>
      <form onSubmit={compare} className="grid-form">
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
        <label>Number of papers: {limit}
          <input type="range" min={1} max={MAX_PAPERS} value={limit} onChange={e => setLimit(Number(e.target.value))} />
        </label>
        <label>Retrieval strategy
          <select value={retrieval} onChange={e => setRetrieval(e.target.value as Retrieval)}>
            {RETRIEVAL_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        <label>Run Qwen on
          <select value={runner} onChange={e => setRunner(e.target.value as ExtractionRunner)}>
            {RUNNER_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        <button type="submit" disabled={busy || !query.trim()}>
          {busy ? 'Finding base papers…' : 'Search and compare'}
        </button>
      </form>
      {busy && <p className="muted" role="status">Searching arXiv (and OpenAlex if arXiv finds too few) and ranking abstracts. The first search loads the embedding model and can take one to two minutes on CPU.</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {result && (
        <div role="status">
          <p>
            {result.job_ids.length
              ? outcome?.runner === 'kaggle'
                ? `Queued ${result.job_ids.length} base papers for “${result.query}”. Each is prepared here, then waits for Kaggle: follow the steps in the Progress tab.`
                : `Queued ${result.job_ids.length} base papers for “${result.query}”. Results appear in the table as each finishes.`
              : 'No papers with abstracts were found. Try a broader topic or year range.'}
            {(result.not_queued ?? []).length > 0 && ` ${result.not_queued!.length} could not be queued (${result.not_queued![0].reason}).`}
          </p>
          {result.papers.length > 0 && (
            <ol className="picked">
              {result.papers.map(p => {
                const sel = (p as { selection?: Selection }).selection ?? {}
                return (
                  <li key={p.paper_id}>
                    {p.title || p.paper_id} <span className="muted">({p.year ?? 'n.d.'}
                    {sel.source && ` · ${SOURCE_NAMES[sel.source] ?? sel.source}`}
                    {sel.relevance_score !== undefined && ` · relevance ${sel.relevance_score.toFixed(2)}`}
                    {sel.full_text_likely ? ' · open full text' : ' · full text uncertain'})</span>
                  </li>
                )
              })}
            </ol>
          )}
        </div>
      )}
    </section>
  )
}
