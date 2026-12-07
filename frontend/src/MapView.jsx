import { useMemo, useRef, useState } from 'react'
import './map.css'

// SVG coordinate space: fixed width, height chosen from the data's shape. PAD keeps edge dots (and covers) visible.
const W = 1000
const PAD = 40
const MIN_H = 420
const MAX_H = 720
const HIT_PX = 24 // nearest-point hover radius in screen pixels (bigger than the 10px dot)

// Fit points to the plot: centre on their bounding box, one scale factor for both axes (no distortion),
// and size the plot height to the layout's aspect ratio so wide maps don't leave a tall empty box.
function fitLayout(points) {
  const xs = points.map((p) => p.x)
  const ys = points.map((p) => p.y)
  const minX = Math.min(...xs), maxX = Math.max(...xs)
  const minY = Math.min(...ys), maxY = Math.max(...ys)
  const dx = Math.max(maxX - minX, 1e-6)
  const dy = Math.max(maxY - minY, 1e-6)
  const H = Math.round(Math.min(MAX_H, Math.max(MIN_H, (W - 2 * PAD) * (dy / dx) + 2 * PAD)))
  const s = Math.min((W - 2 * PAD) / dx, (H - 2 * PAD) / dy)
  const cx = (minX + maxX) / 2
  const cy = (minY + maxY) / 2
  return {
    H,
    placed: points.map((p) => ({ ...p, sx: W / 2 + (p.x - cx) * s, sy: H / 2 - (p.y - cy) * s })), // flip so +y is up
  }
}

const spotifyUrl = (uri) => `https://open.spotify.com/track/${uri.split(':').pop()}`

export default function MapView({ data }) {
  const svgRef = useRef(null)
  const [hovered, setHovered] = useState(null) // index into points
  const [highlight, setHighlight] = useState('') // artist name, '' = none
  const [covers, setCovers] = useState(false)
  const [showList, setShowList] = useState(false)

  const { H, placed: points } = useMemo(() => fitLayout(data.points), [data.points])

  // artists sorted by how many tracks they have in this playlist, for the highlight picker
  const artists = useMemo(() => {
    const counts = new Map()
    for (const p of points) counts.set(p.artist, (counts.get(p.artist) || 0) + 1)
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  }, [points])

  // draw highlighted points last so they sit on top of the muted ones
  const order = useMemo(() => {
    const idx = points.map((_, i) => i)
    if (!highlight) return idx
    return idx.sort((a, b) => (points[a].artist === highlight) - (points[b].artist === highlight))
  }, [points, highlight])

  const onPointerMove = (e) => {
    const svg = svgRef.current
    if (!svg) return
    const rect = svg.getBoundingClientRect()
    const scale = W / rect.width // svg units per screen pixel
    const mx = (e.clientX - rect.left) * scale
    const my = (e.clientY - rect.top) * scale
    let best = null
    let bestD = (HIT_PX * scale) ** 2
    points.forEach((p, i) => {
      const d = (p.sx - mx) ** 2 + (p.sy - my) ** 2
      if (d < bestD) { bestD = d; best = i }
    })
    setHovered(best)
  }

  const hp = hovered != null ? points[hovered] : null
  // tooltip position as a % of the plot box so it tracks the responsive SVG
  const tipStyle = hp
    ? {
        left: `${(hp.sx / W) * 100}%`,
        top: `${(hp.sy / H) * 100}%`,
        transform: `translate(${hp.sx > W * 0.65 ? 'calc(-100% - 14px)' : '14px'}, -50%)`,
      }
    : null

  return (
    <div className="viz-root">
      <div className="viz-header">
        <div>
          <h2 className="viz-title">{data.name || 'Playlist'}</h2>
          <p className="viz-sub">
            {data.embedded} of {data.total_tracks} tracks mapped
            {data.missing > 0 && ` · ${data.missing} still processing or without a preview`}
            {data.method && data.method !== 'trivial' && ` · ${data.method.toUpperCase()}`}
          </p>
        </div>
        <div className="viz-controls">
          <label>
            Highlight{' '}
            <select value={highlight} onChange={(e) => setHighlight(e.target.value)}>
              <option value="">None</option>
              {artists.map(([name, n]) => (
                <option key={name} value={name}>{name} ({n})</option>
              ))}
            </select>
          </label>
          <label>
            <input type="checkbox" checked={covers} onChange={(e) => setCovers(e.target.checked)} /> Covers
          </label>
          <button type="button" onClick={() => setShowList((s) => !s)}>
            {showList ? 'Show map' : 'Show list'}
          </button>
        </div>
      </div>

      {highlight && (
        <div className="viz-legend" aria-hidden="true">
          <span><i className="key key-on" /> {highlight}</span>
          <span><i className="key key-off" /> Other tracks</span>
        </div>
      )}

      {showList ? (
        <table className="viz-table">
          <thead><tr><th>Title</th><th>Artist</th><th className="num">x</th><th className="num">y</th></tr></thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.uri}>
                <td><a href={spotifyUrl(p.uri)} target="_blank" rel="noreferrer">{p.title}</a></td>
                <td>{p.artist}</td>
                <td className="num">{p.x.toFixed(2)}</td>
                <td className="num">{p.y.toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="viz-plot">
          <svg
            ref={svgRef}
            viewBox={`0 0 ${W} ${H}`}
            role="img"
            aria-label={`Map of ${points.length} tracks; similar-sounding tracks are placed closer together`}
            onPointerMove={onPointerMove}
            onPointerLeave={() => setHovered(null)}
            onClick={() => hp && window.open(spotifyUrl(hp.uri), '_blank', 'noreferrer')}
            style={{ cursor: hp ? 'pointer' : 'default' }}
          >
            <defs>
              <clipPath id="cover-clip" clipPathUnits="objectBoundingBox">
                <rect width="1" height="1" rx="0.15" />
              </clipPath>
            </defs>
            {order.map((i) => {
              const p = points[i]
              const muted = highlight && p.artist !== highlight
              const cls = `dot${muted ? ' muted' : ''}${i === hovered ? ' active' : ''}`
              if (covers && p.image_url) {
                const s = i === hovered ? 44 : 30
                return (
                  <image
                    key={p.uri}
                    href={p.image_url}
                    x={p.sx - s / 2}
                    y={p.sy - s / 2}
                    width={s}
                    height={s}
                    clipPath="url(#cover-clip)"
                    opacity={muted ? 0.2 : 1}
                  />
                )
              }
              return <circle key={p.uri} className={cls} cx={p.sx} cy={p.sy} r={i === hovered ? 8 : 5} />
            })}
          </svg>

          {hp && (
            <div className="viz-tip" style={tipStyle} role="status">
              {hp.image_url && <img src={hp.image_url} alt="" />}
              <div>
                <strong>{hp.title}</strong>
                <span>{hp.artist}</span>
                <em>Click to open in Spotify</em>
              </div>
            </div>
          )}
        </div>
      )}
      <p className="viz-note">Closer together means more similar-sounding. The axes themselves have no meaning.</p>
    </div>
  )
}
