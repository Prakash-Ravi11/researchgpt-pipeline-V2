import { useEffect, useState } from 'react'
import { api, errorMessage, TERMINAL_JOB_STATES, type FieldValue, type Job } from './api/client'

const POLL_MS = 2000

export function JobView({ jobId }: { jobId: string }) {
  const [job, setJob] = useState<Job | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined
    let cancelled = false
    async function poll() {
      try {
        const { data, error: apiError } = await api.GET('/api/jobs/{job_id}', { params: { path: { job_id: jobId } } })
        if (cancelled) return
        if (!data) { setError(errorMessage(apiError)); return }
        setJob(data)
        if (!TERMINAL_JOB_STATES.has(data.status)) timer = setTimeout(poll, POLL_MS)
      } catch {
        if (!cancelled) { setError('API unreachable; retrying'); timer = setTimeout(poll, POLL_MS) }
      }
    }
    poll()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [jobId])

  if (error && !job) return <section className="card error">{error}</section>
  if (!job) return <section className="card">Loading job…</section>
  const fields = Object.entries(job.result?.fields ?? {})

  return (
    <section className="card">
      <h2>Job <code>{job.job_id}</code></h2>
      <p>Status: <strong>{job.status}</strong>
        {job.result && <> · paper {job.result.status} ({job.result.acquisition_status})</>}
        {job.error && <> · error {job.error}</>}
      </p>
      {fields.length > 0 && (
        <table>
          <thead><tr><th>Field</th><th>Value</th><th>Status</th><th>Evidence</th></tr></thead>
          <tbody>
            {fields.flatMap(([name, values]) => values.map((v: FieldValue, i) => (
              <tr key={`${name}-${i}`}>
                <td>{name}</td>
                <td>{v.value ?? <em>abstained</em>}</td>
                <td>{v.status}{v.abstain_reason ? ` (${v.abstain_reason})` : ''}</td>
                <td>{v.evidence_span ? <q>{v.evidence_span}</q> : '—'}</td>
              </tr>
            )))}
          </tbody>
        </table>
      )}
      {job.result?.errors?.length ? (
        <ul className="error">{job.result.errors.map((e, i) => <li key={i}>{Object.values(e).join(': ')}</li>)}</ul>
      ) : null}
    </section>
  )
}
