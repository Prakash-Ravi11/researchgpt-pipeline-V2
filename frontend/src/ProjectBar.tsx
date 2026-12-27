import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, errorMessage, type ProjectSummary } from './api/client'

/**
 * Project picker: a dropdown list where every project has its own Delete
 * button (a native <select> cannot hold buttons). Deleting asks for
 * confirmation in that project's row.
 */
export function ProjectBar({ projectId, onSelect, refreshKey }: {
  projectId: string; onSelect: (id: string) => void; refreshKey: number
}) {
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [draft, setDraft] = useState('')
  const [open, setOpen] = useState(false)
  const [confirming, setConfirming] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    api.GET('/api/projects').then(({ data }) => { if (data) setProjects(data) }).catch(() => {})
  }, [refreshKey, reloadKey])

  // Close on a click outside the list or on Escape.
  useEffect(() => {
    if (!open) return
    const onClick = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) close() }
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
    document.addEventListener('mousedown', onClick)
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('mousedown', onClick); document.removeEventListener('keydown', onKey) }
  }, [open])

  const current = projects.find(p => p.project_id === projectId)
  const papers = (p: ProjectSummary) => `${p.papers ?? p.jobs} paper${(p.papers ?? p.jobs) === 1 ? '' : 's'}`

  function close() { setOpen(false); setConfirming(null) }

  function select(id: string) {
    close(); setMessage(null)
    onSelect(id)
  }

  function create(event: FormEvent) {
    event.preventDefault()
    const name = draft.trim()
    if (name) { select(name); setDraft('') }
  }

  async function remove(id: string) {
    setBusy(true); setMessage(null)
    try {
      const { data, error } = await api.DELETE('/api/projects/{project_id}', { params: { path: { project_id: id } } })
      if (!data) { setMessage(errorMessage(error)); return }
      setMessage(`Deleted “${data.project_id}”${data.index_deleted ? '' : ' (its search index could not be removed)'}.`)
      if (id === projectId) {
        const next = projects.find(p => p.project_id !== id)
        onSelect(next ? next.project_id : 'my-review')
      }
      setReloadKey(k => k + 1)
    } catch {
      setMessage('API unreachable')
    } finally { setBusy(false); setConfirming(null) }
  }

  return (
    <div className="project-bar">
      <div className="project-picker" ref={box}>
        <span className="picker-label">Project</span>
        <button type="button" className="picker-toggle" aria-haspopup="listbox" aria-expanded={open}
                onClick={() => (open ? close() : setOpen(true))}>
          {projectId} {current ? `· ${papers(current)}` : '(new)'} <span aria-hidden="true">▾</span>
        </button>
        {open && (
          <ul className="picker-list" role="listbox" aria-label="Projects">
            {projects.length === 0 && <li className="muted picker-empty">No projects yet</li>}
            {projects.map(p => (
              <li key={p.project_id} role="option" aria-selected={p.project_id === projectId}
                  className={p.project_id === projectId ? 'selected' : ''}>
                {confirming === p.project_id ? (
                  <div className="picker-confirm">
                    <span>
                      Delete “{p.project_id}” and its {papers(p)}, results and history? This cannot be undone.
                      {p.running > 0 && ' A paper is running: wait for it to finish first.'}
                    </span>
                    <div className="row">
                      <button type="button" className="danger" disabled={busy || p.running > 0}
                              onClick={() => remove(p.project_id)}>Yes, delete</button>
                      <button type="button" disabled={busy} onClick={() => setConfirming(null)}>Keep</button>
                    </div>
                  </div>
                ) : (
                  <div className="picker-row">
                    <button type="button" className="picker-name" onClick={() => select(p.project_id)}>
                      {p.project_id} <span className="muted">· {papers(p)}</span>
                    </button>
                    <button type="button" className="picker-delete" aria-label={`Delete project ${p.project_id}`}
                            title="Delete this project" onClick={() => setConfirming(p.project_id)}>Delete</button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      <form onSubmit={create} className="row">
        <input value={draft} onChange={e => setDraft(e.target.value)} placeholder="New project name" maxLength={200} />
        <button type="submit" disabled={!draft.trim()}>Create</button>
      </form>
      {message && <p className="muted" role="status">{message}</p>}
    </div>
  )
}
