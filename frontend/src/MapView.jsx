import { useEffect, useMemo, useRef, useState } from 'react'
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
  // svg units per screen pixel, so dots and covers keep the same on-screen size however wide the map is drawn
  const [unit, setUnit] = useState(1)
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

  useEffect(() => {
    const svg = svgRef.current
    if (!svg) return
    const ro = new ResizeObserver(([entry]) => {
      const w = entry.contentRect.width
      if (w > 0) setUnit(W / w)
    })
    ro.observe(svg)
    return () => ro.disconnect()
  }, [showList])

  // index of the point nearest the pointer, within HIT_PX screen pixels, or null
  const nearestPoint = (e) => {
    const svg = svgRef.current
    if (!svg) return null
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
    return best
  }

  // Mouse: hover shows the tooltip, click opens Spotify.
  // Touch/pen: there is no hover, so the first tap selects a track (tooltip) and a second tap on it opens Spotify;
  // tapping empty space clears it. Touch moves are left alone so the page still scrolls over the map.
  const [pointerType, setPointerType] = useState('mouse')
  const onPointerDown = (e) => setPointerType(e.pointerType)
  const onPointerMove = (e) => { if (e.pointerType === 'mouse') setHovered(nearestPoint(e)) }
  const onPointerLeave = (e) => { if (e.pointerType === 'mouse') setHovered(null) }
  const onClick = (e) => {
    const i = nearestPoint(e)
    if (pointerType === 'mouse' || i === hovered) {
      if (i != null) window.open(spotifyUrl(points[i].uri), '_blank', 'noreferrer')
    } else {
      setHovered(i)
    }
  }
  const isTouch = pointerType !== 'mouse'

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
            {data.method && data.method !== 'trivial' && ` · ${data.method}`}
          </p>
        </div>
        <div className="viz-controls">
          <label>
            highlight
            <select value={highlight} onChange={(e) => setHighlight(e.target.value)}>
              <option value="">none</option>
              {artists.map(([name, n]) => (
                <option key={name} value={name}>{name} ({n})</option>
              ))}
            </select>
          </label>
          <label>
            <input type="checkbox" checked={covers} onChange={(e) => setCovers(e.target.checked)} /> covers
          </label>
          <button type="button" onClick={() => setShowList((s) => !s)}>
            {showList ? 'show map' : 'show list'}
          </button>
        </div>
      </div>

      {highlight && (
        <div className="viz-legend" aria-hidden="true">
          <span><i className="key key-on" /> {highlight}</span>
          <span><i className="key key-off" /> other tracks</span>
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
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerLeave={onPointerLeave}
            onClick={onClick}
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
                const s = (i === hovered ? 40 : 27) * Math.min(unit, 1.6) // covers shrink a little on phones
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
              return <circle key={p.uri} className={cls} cx={p.sx} cy={p.sy} r={(i === hovered ? 7 : 4.5) * unit} strokeWidth={1.8 * unit} />
            })}
          </svg>

          {hp && (
            <div className="viz-tip" style={tipStyle} role="status">
              {hp.image_url && <img src={hp.image_url} alt="" />}
              <div>
                <strong>{hp.title}</strong>
                <span>{hp.artist}</span>
                <em>{isTouch ? 'tap again to open in spotify' : 'click to open in spotify'}</em>
              </div>
            </div>
          )}
        </div>
      )}
      <p className="viz-note">closer together = more similar-sounding. the axes themselves mean nothing.</p>
    </div>
  )
}
