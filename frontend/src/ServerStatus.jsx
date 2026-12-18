import { useEffect, useRef, useState } from 'react'
import './server-status.css'

const SLOW_MS = 3000 // past this with no answer, assume a Render cold start
const TIMEOUT_MS = 75000 // a cold start can take ~1 min; give up after this

// state: checking | waking | online | degraded | asleep
const LABELS = {
  checking: 'checking…',
  waking: 'waking up… (~1 min)',
  online: 'online',
  degraded: 'online, database down',
  asleep: 'asleep or unreachable',
}

// Small corner widget: pings the backend root to wake the Render server and shows its state.
// Every failure (network error, timeout, 5xx, non-JSON proxy page) becomes a status, never a thrown error.
export default function ServerStatus() {
  const [state, setState] = useState('checking')
  const [checkedAt, setCheckedAt] = useState(null)
  const ctrlRef = useRef(null)

  const ping = async () => {
    ctrlRef.current?.abort()
    const ctrl = new AbortController()
    ctrlRef.current = ctrl
    const slow = setTimeout(() => setState('waking'), SLOW_MS)
    const timeout = setTimeout(() => ctrl.abort(), TIMEOUT_MS)
    setState('checking')

    let next = 'asleep'
    try {
      const res = await fetch('/api', { signal: ctrl.signal, cache: 'no-store' })
      const data = res.ok ? await res.json().catch(() => null) : null
      if (data) next = data.db === 'connected' ? 'online' : 'degraded'
    } catch {
      if (ctrl.signal.aborted && ctrlRef.current !== ctrl) return // superseded by a newer ping
    } finally {
      clearTimeout(slow)
      clearTimeout(timeout)
    }
    if (ctrlRef.current !== ctrl) return
    setState(next)
    setCheckedAt(new Date())
  }

  // ping on load; deferred so state isn't set mid-effect, and cleanup cancels StrictMode's first run
  useEffect(() => {
    const t = setTimeout(ping, 0)
    return () => {
      clearTimeout(t)
      ctrlRef.current?.abort()
      ctrlRef.current = null
    }
  }, [])

  const busy = state === 'checking' || state === 'waking'

  return (
    <aside className="srv" aria-live="polite">
      <div className="srv-row">
        <span className={`srv-dot srv-${state}`} aria-hidden="true" />
        <span className="srv-label">server {LABELS[state]}</span>
      </div>
      {checkedAt && !busy && (
        <div className="srv-time">checked {checkedAt.toLocaleTimeString([], { timeZoneName: 'short' })}</div>
      )}
      <button type="button" onClick={ping} disabled={busy}>
        {busy ? 'pinging…' : 'ping wakeup'}
      </button>
    </aside>
  )
}
