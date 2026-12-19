import { useCallback, useEffect, useState } from 'react'
import { ACTIVE_JOB_STATES, api, errorMessage, type Review } from './api/client'

const POLL_MS = 3000

type State = { projectId: string; review: Review | null; error: string | null; loaded: boolean }

/** Project review data; polls while any job is queued or running. */
export function useProjectReview(projectId: string) {
  const [state, setState] = useState<State>({ projectId, review: null, error: null, loaded: false })
  const [tick, setTick] = useState(0)

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined

    async function load() {
      try {
        const { data, error, response } = await api.GET('/api/projects/{project_id}/review', {
          params: { path: { project_id: projectId } },
        })
        if (cancelled) return
        if (response.status === 404) {
          setState({ projectId, review: null, error: null, loaded: true })
        } else if (!data) {
          setState(s => ({ ...s, projectId, error: errorMessage(error), loaded: true }))
        } else {
          setState({ projectId, review: data, error: null, loaded: true })
          if (data.papers.some(p => ACTIVE_JOB_STATES.has(p.job_status))) timer = setTimeout(load, POLL_MS)
        }
      } catch {
        if (cancelled) return
        setState(s => ({ ...s, projectId, error: 'API unreachable; retrying', loaded: true }))
        timer = setTimeout(load, POLL_MS)
      }
    }

    load()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [projectId, tick])

  const refresh = useCallback(() => setTick(t => t + 1), [])
  // Ignore state left over from the previously selected project.
  const current = state.projectId === projectId ? state : { review: null, error: null, loaded: false }
  return { review: current.review, error: current.error, loading: !current.loaded, refresh }
}
