import { useEffect, useState } from 'react'
import { api } from './api/client'
import { AskPanel } from './AskPanel'
import { ComparePanel } from './ComparePanel'
import { ProgressPanel } from './ProgressPanel'
import { ProjectBar } from './ProjectBar'
import { ReviewTable } from './ReviewTable'
import { useProjectReview } from './useProjectReview'

type Health = 'checking' | 'ok' | 'unreachable'
type Tab = 'find' | 'progress' | 'review' | 'ask'
const TABS: Tab[] = ['find', 'progress', 'review', 'ask']
const tabFromHash = (): Tab => (TABS as string[]).includes(location.hash.slice(1)) ? location.hash.slice(1) as Tab : 'find'
const PROJECT_KEY = 'researchgpt.project'

export default function App() {
  const [health, setHealth] = useState<Health>('checking')
  const [projectId, setProjectId] = useState(() => localStorage.getItem(PROJECT_KEY) || 'my-review')
  const [tab, setTabState] = useState<Tab>(tabFromHash)
  // The URL hash mirrors the tab, so #progress and #review are linkable.
  const setTab = (t: Tab) => { if (location.hash !== '#' + t) location.hash = t; setTabState(t) }
  useEffect(() => {
    const onHash = () => setTabState(tabFromHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  const [projectsVersion, setProjectsVersion] = useState(0)
  // The topic being searched, while a Search and compare request is in flight.
  const [searching, setSearching] = useState<string | null>(null)
  const { review, error, loading, refresh } = useProjectReview(projectId)

  useEffect(() => {
    let cancelled = false
    api.GET('/api/health')
      .then(({ response }) => { if (!cancelled) setHealth(response.ok ? 'ok' : 'unreachable') })
      .catch(() => { if (!cancelled) setHealth('unreachable') })
    return () => { cancelled = true }
  }, [])

  useEffect(() => { localStorage.setItem(PROJECT_KEY, projectId) }, [projectId])

  function selectProject(id: string) {
    setProjectId(id)
    setTab('find')
  }

  function queued() {
    setProjectsVersion(v => v + 1)
    refresh()
    setTab('progress')
  }

  const empty = !loading && !review
  return (
    <main>
      <header className="row space-between">
        <div className="row">
          <h1>ResearchGPT</h1>
          <span className={`badge badge-${health}`}>API {health}</span>
        </div>
        <ProjectBar projectId={projectId} onSelect={selectProject} refreshKey={projectsVersion} />
      </header>

      <nav className="tabs" role="tablist">
        {TABS.map(t => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? 'active' : ''} onClick={() => setTab(t)}>
            {{ find: 'Search and compare', progress: 'Progress', review: 'Comparison table', ask: 'Ask the papers' }[t]}
          </button>
        ))}
      </nav>

      {error && <p className="error" role="alert">{error}</p>}
      {searching && tab !== 'find' && (
        <p className="card muted" role="status">
          Still finding base papers for “{searching}”… they appear here once queued.
        </p>
      )}
      {/* Kept mounted (only hidden) so a running search and its result survive switching tabs. */}
      <div hidden={tab !== 'find'}>
        <ComparePanel projectId={projectId} onQueued={queued} onSearching={setSearching} />
      </div>
      {tab !== 'find' && loading && <section className="card">Loading…</section>}
      {tab !== 'find' && empty && (
        <section className="card">No papers in “{projectId}” yet. Use Search and compare to add some.</section>
      )}
      {tab === 'progress' && review && <ProgressPanel review={review} onChanged={refresh} />}
      {tab === 'review' && review && <ReviewTable review={review} onChanged={refresh} />}
      {/* Kept mounted so an answer that is still being written survives switching tabs. */}
      <div hidden={tab !== 'ask' || !review}>
        <AskPanel projectId={projectId} />
      </div>
    </main>
  )
}
