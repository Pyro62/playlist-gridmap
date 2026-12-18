import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import MapView from './MapView'
import ServerStatus from './ServerStatus'

// a Render cold start (~1 min) plus a first UMAP run (~20s) has to fit inside this
const TIMEOUT_MS = 90000

// user-facing messages; raw backend errors go to the console, never on the page
const MSG = {
  unreachable: "Couldn't reach the server. It may be asleep: press Ping wakeup, wait for Online, then try again.",
  waking: 'The server is waking up or busy. Give it a minute, then try again.',
  timeout: 'The server took too long to respond. It may still be waking up; try again in a minute.',
  ingest: "Couldn't read that playlist. Check that it's a link to a public Spotify playlist.",
  display: "Couldn't build the map for this playlist. Try again in a moment.",
}

class TimeoutError extends Error {}

// fetch JSON, turning every failure into one of the MSG texts. Aborts via ctrl (a newer request or the timeout).
async function fetchJson(url, { stage, ctrl, ...options }) {
  const timer = setTimeout(() => ctrl.abort(new TimeoutError()), TIMEOUT_MS)
  try {
    let response
    try {
      response = await fetch(url, { ...options, signal: ctrl.signal })
    } catch (err) {
      if (ctrl.signal.aborted) throw ctrl.signal.reason instanceof TimeoutError ? new Error(MSG.timeout, { cause: err }) : err
      console.error(`${url}: network error`, err)
      throw new Error(MSG.unreachable, { cause: err })
    }
    const data = await response.json().catch(() => null)
    if (response.ok && data) return data
    console.error(`${url}: HTTP ${response.status}`, data)
    if ([502, 503, 504].includes(response.status) || response.ok) throw new Error(MSG.waking) // proxy / sleeping host
    throw new Error(MSG[stage])
  } finally {
    clearTimeout(timer)
  }
}

function App() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [playlistUrl, setPlaylistUrl] = useState(searchParams.get('playlist') || '')
  const [mapData, setMapData] = useState(null)
  const [mappedPlaylist, setMappedPlaylist] = useState(null) // the playlist mapData belongs to
  const [status, setStatus] = useState(null) // { busy, text, error }
  const runRef = useRef(null) // AbortController of the request in flight

  // ingest first so any new tracks get queued for the embed worker, then build the map from what's embedded
  const mapPlaylist = async (input, { ingest = true } = {}) => {
    const playlist = input.trim()
    if (!playlist) return
    runRef.current?.abort()
    const ctrl = new AbortController()
    runRef.current = ctrl

    // a different playlist: drop the old map so it isn't shown under this one's progress or error
    if (playlist !== mappedPlaylist) {
      setMapData(null)
      setMappedPlaylist(null)
    }

    const q = `playlist_id=${encodeURIComponent(playlist)}`
    try {
      if (ingest) {
        setStatus({ busy: true, text: 'Reading playlist' })
        await fetchJson(`/api/playlist/ingest?${q}`, { method: 'POST', stage: 'ingest', ctrl })
      }
      setStatus({ busy: true, text: 'Building map (the first one after a restart can take ~20s)' })
      const data = await fetchJson(`/api/playlist/display?${q}`, { stage: 'display', ctrl })
      if (runRef.current !== ctrl) return
      setMapData(data)
      setMappedPlaylist(playlist)
      setSearchParams({ playlist }, { replace: true }) // shareable / reloadable link
      setStatus(
        data.embedded === 0
          ? { text: 'No tracks are embedded yet; the worker is processing them. Try Refresh in a bit.' }
          : null,
      )
    } catch (error) {
      if (runRef.current !== ctrl) return // superseded by a newer request
      setStatus({ error: true, text: error.message })
    }
  }

  // ?playlist=… in the URL: load the map straight away (no re-ingest)
  useEffect(() => {
    const p = searchParams.get('playlist')
    if (!p) return
    // deferred to a callback (not set state mid-effect); cleanup also stops StrictMode's double-run fetching twice
    const t = setTimeout(() => mapPlaylist(p, { ingest: false }), 0)
    return () => clearTimeout(t)
    // run once on first load only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const busy = status?.busy

  const hasMap = mapData && mapData.points.length > 0

  return (
    <div className={`app${hasMap ? ' has-map' : ''}`}>
      <ServerStatus />
      <h1 className="brand">playlist gridmap</h1>

      <main className="main">
        <form className="search" onSubmit={(e) => { e.preventDefault(); mapPlaylist(playlistUrl) }}>
          <input
            type="text"
            value={playlistUrl}
            onChange={(e) => setPlaylistUrl(e.target.value)}
            placeholder="paste a spotify playlist link"
            aria-label="Spotify playlist link"
            spellCheck={false}
            autoComplete="off"
          />
          <button type="submit" disabled={busy}>map</button>
          {mappedPlaylist && (
            <button
              type="button"
              disabled={busy}
              onClick={() => mapPlaylist(mappedPlaylist, { ingest: false })}
              title="Rebuild this map with any newly processed tracks"
            >
              refresh
            </button>
          )}
        </form>

        {status ? (
          <p role={status.error ? 'alert' : 'status'} className={`status${status.error ? ' error' : ''}${status.busy ? ' busy' : ''}`}>
            {status.text}
          </p>
        ) : (
          !hasMap && <p className="hint">similar-sounding tracks land close together.</p>
        )}

        {hasMap && <MapView data={mapData} />}
      </main>

      <footer className="footer">
        <a href="https://github.com/Pyro62/spotify-visualizer" target="_blank" rel="noreferrer">github</a>
        <span aria-hidden="true">/</span>
        <span>30s previews · umap</span>
      </footer>
    </div>
  )
}

export default App
