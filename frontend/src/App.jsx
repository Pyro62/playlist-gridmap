import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import MapView from './MapView'

function App() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [result, setResult] = useState(null)
  const [loading, setLoading] = useState(false)
  const [playlistUrl, setPlaylistUrl] = useState(searchParams.get('playlist') || '')
  const [mapData, setMapData] = useState(null)
  const [status, setStatus] = useState(null) // { busy, text, error }

  const check = async () => {
    setLoading(true)
    try {
      const response = await fetch('/api')
      const data = await response.json()
      setResult({ success: true, data })
    } catch (error) {
      setResult({ success: false, error: error.message })
    } finally {
      setLoading(false)
    }
  }

  const fetchJson = async (url, options) => {
    const response = await fetch(url, options)
    const data = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`)
    return data
  }

  // ingest first so any new tracks get queued for the embed worker, then build the map from what's embedded
  const mapPlaylist = async (playlist, { ingest = true } = {}) => {
    if (!playlist.trim()) return
    const q = `playlist_id=${encodeURIComponent(playlist.trim())}`
    try {
      if (ingest) {
        setStatus({ busy: true, text: 'Reading playlist…' })
        await fetchJson(`/api/playlist/ingest?${q}`, { method: 'POST' })
      }
      setStatus({ busy: true, text: 'Building map… (the first map after a restart can take ~20s)' })
      const data = await fetchJson(`/api/playlist/display?${q}`)
      setMapData(data)
      setSearchParams({ playlist: playlist.trim() }, { replace: true }) // shareable / reloadable link
      setStatus(
        data.embedded === 0
          ? { text: 'No tracks are embedded yet; the worker is processing them. Try Refresh in a bit.' }
          : null,
      )
    } catch (error) {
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

  return (
    <div style={{ padding: '12px 16px', fontFamily: 'system-ui, sans-serif', textAlign: 'center' }}>
      <h1>music gridmap</h1>

      <button onClick={check} disabled={loading}>
        {loading ? 'Checking...' : 'Sanity Check'}
      </button>

      <form
        style={{ marginTop: '20px' }}
        onSubmit={(e) => { e.preventDefault(); mapPlaylist(playlistUrl) }}
      >
        <input
          type="text"
          value={playlistUrl}
          onChange={(e) => setPlaylistUrl(e.target.value)}
          placeholder="Spotify playlist URL"
          style={{ padding: '6px', width: '280px', maxWidth: '70vw' }}
        />
        <button type="submit" disabled={busy} style={{ marginLeft: '8px' }}>
          {busy ? 'Working…' : 'Map playlist'}
        </button>
        {mapData && (
          <button
            type="button"
            disabled={busy}
            onClick={() => mapPlaylist(playlistUrl, { ingest: false })}
            style={{ marginLeft: '8px' }}
          >
            Refresh
          </button>
        )}
      </form>

      {status && (
        <p style={{ marginTop: '10px', color: status.error ? 'crimson' : 'inherit' }}>
          {status.error ? `Error: ${status.text}` : status.text}
        </p>
      )}

      {mapData && mapData.points.length > 0 && <MapView data={mapData} />}

      {result && (
        <p style={{ marginTop: '20px', color: result.success ? 'green' : 'red' }}>
          {result.success ? JSON.stringify(result.data) : `Error: ${result.error}`}
        </p>
      )}
    </div>
  )
}

export default App
