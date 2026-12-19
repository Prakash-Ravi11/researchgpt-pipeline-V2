import { useEffect, useState, type FormEvent } from 'react'
import { api, type ProjectSummary } from './api/client'

export function ProjectBar({ projectId, onSelect, refreshKey }: {
  projectId: string; onSelect: (id: string) => void; refreshKey: number
}) {
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [draft, setDraft] = useState('')

  useEffect(() => {
    api.GET('/api/projects').then(({ data }) => { if (data) setProjects(data) }).catch(() => {})
  }, [refreshKey])

  const known = projects.some(p => p.project_id === projectId)

  function create(event: FormEvent) {
    event.preventDefault()
    const name = draft.trim()
    if (name) { onSelect(name); setDraft('') }
  }

  return (
    <div className="project-bar">
      <label>Project
        <select value={projectId} onChange={e => onSelect(e.target.value)}>
          {!known && <option value={projectId}>{projectId} (new)</option>}
          {projects.map(p => (
            <option key={p.project_id} value={p.project_id}>{p.project_id} · {p.jobs} papers</option>
          ))}
        </select>
      </label>
      <form onSubmit={create} className="row">
        <input value={draft} onChange={e => setDraft(e.target.value)} placeholder="New project name" maxLength={200} />
        <button type="submit" disabled={!draft.trim()}>Create</button>
      </form>
    </div>
  )
}
