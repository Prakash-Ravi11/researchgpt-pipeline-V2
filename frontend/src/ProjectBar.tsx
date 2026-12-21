import { useEffect, useState, type FormEvent } from 'react'
import { api, errorMessage, type ProjectSummary } from './api/client'

export function ProjectBar({ projectId, onSelect, refreshKey }: {
  projectId: string; onSelect: (id: string) => void; refreshKey: number
}) {
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [draft, setDraft] = useState('')
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    api.GET('/api/projects').then(({ data }) => { if (data) setProjects(data) }).catch(() => {})
  }, [refreshKey, reloadKey])

  const current = projects.find(p => p.project_id === projectId)

  function select(id: string) {
    setConfirming(false); setMessage(null)
    onSelect(id)
  }

  function create(event: FormEvent) {
    event.preventDefault()
    const name = draft.trim()
    if (name) { select(name); setDraft('') }
  }

  async function remove() {
    setBusy(true); setMessage(null)
    try {
      const { data, error } = await api.DELETE('/api/projects/{project_id}', {
        params: { path: { project_id: projectId } },
      })
      if (!data) { setMessage(errorMessage(error)); return }
      setMessage(`Deleted “${data.project_id}” (${data.jobs_deleted} job(s))${data.index_deleted ? '' : '; its search index could not be removed'}.`)
      const next = projects.find(p => p.project_id !== projectId)
      onSelect(next ? next.project_id : 'my-review')
      setReloadKey(k => k + 1)
    } catch {
      setMessage('API unreachable')
    } finally { setBusy(false); setConfirming(false) }
  }

  return (
    <div className="project-bar">
      <label>Project
        <select value={projectId} onChange={e => select(e.target.value)}>
          {!current && <option value={projectId}>{projectId} (new)</option>}
          {projects.map(p => (
            <option key={p.project_id} value={p.project_id}>{p.project_id} · {p.papers ?? p.jobs} papers</option>
          ))}
        </select>
      </label>
      {current && !confirming && (
        <button type="button" onClick={() => setConfirming(true)} title="Delete this project and all its results">Delete</button>
      )}
      <form onSubmit={create} className="row">
        <input value={draft} onChange={e => setDraft(e.target.value)} placeholder="New project name" maxLength={200} />
        <button type="submit" disabled={!draft.trim()}>Create</button>
      </form>
      {current && confirming && (
        <div className="cancel-row" role="alertdialog" aria-label="Confirm project deletion">
          <span>
            Permanently delete “{projectId}”: {current.papers ?? current.jobs} paper(s), all results, history and its
            search index? This cannot be undone.{current.running > 0 && ' A paper is running: wait for it to finish first.'}
          </span>
          <button type="button" className="danger" disabled={busy || current.running > 0} onClick={remove}>Yes, delete it</button>
          <button type="button" disabled={busy} onClick={() => setConfirming(false)}>Keep it</button>
        </div>
      )}
      {message && <p className="muted" role="status">{message}</p>}
    </div>
  )
}
