import { useState, type FormEvent } from 'react'
import { API_BASE, errorMessage, type AskRequest } from './api/client'

// Events of POST /api/projects/{id}/ask (newline-delimited JSON; see pipeline/chat.py).
type ChatPassage = { number: number; paper_id: string; ref: number; title: string; section: string; chunk_id: string; text: string }
type Citation = {
  number: number; cited_number: number; quote: string; point: string; verified: boolean; relocated: boolean
  reason: string | null; ref: number | null
}
type Done = { answer: string; citations: Citation[]; verified: number; cited: number; seconds: number; note?: string }
type ChatEvent =
  | { type: 'status'; text: string }
  | { type: 'passages'; passages: ChatPassage[] }
  | { type: 'token'; text: string }
  | ({ type: 'done' } & Done)
  | { type: 'error'; message: string }

type Turn = {
  projectId: string; question: string; status: string | null; passages: ChatPassage[]
  answer: string; done: Done | null; error: string | null
}

const REASONS: Record<string, string> = {
  quote_not_in_passage: 'not found word for word in that passage',
  quote_ambiguous: 'found in more than one place',
  no_such_passage: 'cites a passage that was not given',
}

// Qwen answers in JSON ({"points": [{"passage", "quote", "point"}]}). While it
// streams, each finished "point" string is shown as soon as it is complete.
const POINT = /"point"\s*:\s*("(?:[^"\\]|\\.)*")/g
function streamedPoints(raw: string): string[] {
  const out: string[] = []
  for (const m of raw.matchAll(POINT)) {
    try { out.push(JSON.parse(m[1]) as string) } catch { /* not finished yet */ }
  }
  return out
}

/** Calls onEvent for each event line of an NDJSON response as it arrives. */
async function readEvents(response: Response, onEvent: (e: ChatEvent) => void) {
  const reader = response.body!.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    buffer += decoder.decode(value, { stream: !done })
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines) if (line.trim()) onEvent(JSON.parse(line) as ChatEvent)
    if (done) break
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer) as ChatEvent)
}

export function AskPanel({ projectId }: { projectId: string }) {
  const [question, setQuestion] = useState('')
  const [turns, setTurns] = useState<Turn[]>([])
  const [busy, setBusy] = useState(false)
  const shown = turns.filter(t => t.projectId === projectId)

  const update = (index: number, change: (t: Turn) => Partial<Turn>) =>
    setTurns(all => all.map((t, i) => i === index ? { ...t, ...change(t) } : t))

  async function ask(event: FormEvent) {
    event.preventDefault()
    const q = question.trim()
    if (!q) return
    const index = turns.length
    setTurns(all => [...all, { projectId, question: q, status: 'Sending…', passages: [], answer: '', done: null, error: null }])
    setQuestion(''); setBusy(true)
    try {
      const body: AskRequest = { question: q }
      const response = await fetch(`${API_BASE}/api/projects/${encodeURIComponent(projectId)}/ask`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      })
      if (!response.ok) {
        const detail = await response.json().catch(() => null)
        update(index, () => ({ status: null, error: errorMessage(detail) }))
        return
      }
      await readEvents(response, e => {
        if (e.type === 'status') update(index, () => ({ status: e.text + '…' }))
        else if (e.type === 'passages') update(index, () => ({ passages: e.passages, status: `Qwen is reading ${e.passages.length} passage(s)…` }))
        else if (e.type === 'token') update(index, t => ({ answer: t.answer + e.text, status: 'Qwen is writing the answer…' }))
        else if (e.type === 'done') update(index, () => ({ done: e, answer: e.answer, status: null }))
        else if (e.type === 'error') update(index, () => ({ error: e.message, status: null }))
      })
    } catch {
      update(index, () => ({ status: null, error: 'API unreachable' }))
    } finally { setBusy(false) }
  }

  return (
    <section className="card">
      <h2>Ask the papers</h2>
      <p className="muted">
        Answers come only from passages of this project’s finished papers. Each point Qwen makes comes with a quote,
        and every quote is checked word for word. Each question is answered on its own. On this computer an answer can
        take a minute or two.
      </p>
      {shown.map((t, i) => <TurnView key={i} turn={t} />)}
      <form onSubmit={ask} className="ask-form">
        <textarea value={question} onChange={e => setQuestion(e.target.value)} maxLength={500} rows={2}
                  placeholder="e.g. Which papers evaluate without reference answers, and how?"
                  onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); e.currentTarget.form?.requestSubmit() } }} />
        <button type="submit" disabled={busy || question.trim().length < 3}>{busy ? 'Answering…' : 'Ask'}</button>
      </form>
    </section>
  )
}

function TurnView({ turn }: { turn: Turn }) {
  const done = turn.done
  return (
    <article className="turn">
      <p className="question">{turn.question}</p>
      {turn.status && <p className="muted" role="status">{turn.status}</p>}
      {!done && turn.answer && (
        <ul className="answer">{streamedPoints(turn.answer).map((point, i) => <li key={i}>{point}</li>)}</ul>
      )}
      {turn.error && <p className="error" role="alert">{turn.error}</p>}
      {done && done.note === 'no_passages' && <p className="muted">No passages matched this question.</p>}
      {done && done.note === 'no_answer' && <p className="muted">Qwen found nothing in these passages that answers the question.</p>}
      {done && !done.note && (
        done.cited === 0
          ? <p className="error">Qwen gave no quote for this answer: treat it as unsupported.</p>
          : <>
              <p className={done.verified === done.cited ? 'muted' : 'error'}>
                {done.verified} of {done.cited} quote(s) found word for word in the papers · {done.seconds} s
              </p>
              <ul className="citations">
                {done.citations.map((c, i) => (
                  <li key={i} className={c.verified ? 'found' : 'not-found'}>
                    <div className="answer">{c.point}</div>
                    <span>{c.verified ? '✓' : '✗'} P{c.number}{c.ref != null && ` · paper [${c.ref}]`}</span> “{c.quote}”
                    {c.relocated && <span className="muted"> · Qwen cited P{c.cited_number}; the quote is in P{c.number}</span>}
                    {!c.verified && c.reason && <span className="muted"> · {REASONS[c.reason] ?? c.reason}</span>}
                  </li>
                ))}
              </ul>
            </>
      )}
      {turn.passages.length > 0 && (
        <details>
          <summary className="muted">Passages Qwen was given ({turn.passages.length})</summary>
          <ol className="passages">
            {turn.passages.map(p => (
              <li key={p.number} value={p.number}>
                <span className="muted">P{p.number} · paper [{p.ref}] {p.title} · {p.section || 'body'}</span>
                <div>{p.text}</div>
              </li>
            ))}
          </ol>
        </details>
      )}
    </article>
  )
}
