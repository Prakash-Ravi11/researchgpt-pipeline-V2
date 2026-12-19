import { useEffect, useState } from 'react'
import { api } from './api/client'
import { JobForm } from './JobForm'
import { JobView } from './JobView'

type Health = 'checking' | 'ok' | 'unreachable'

export default function App() {
  const [health, setHealth] = useState<Health>('checking')
  const [jobId, setJobId] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api.GET('/api/health')
      .then(({ response }) => { if (!cancelled) setHealth(response.ok ? 'ok' : 'unreachable') })
      .catch(() => { if (!cancelled) setHealth('unreachable') })
    return () => { cancelled = true }
  }, [])

  return (
    <main>
      <header>
        <h1>ResearchGPT</h1>
        <span className={`badge badge-${health}`}>API {health}</span>
      </header>
      <JobForm onSubmitted={setJobId} />
      {jobId && <JobView key={jobId} jobId={jobId} />}
    </main>
  )
}
