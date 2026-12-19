import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { formatDay, labelIndices, niceTicks, segments } from './scale'

export type TimePoint = {
  week: string // ISO date of the week's Monday
  value: number | null // null = no data that week (a gap in the line)
  detail: string // secondary tooltip / table text, e.g. "4 games"
}

const W = 640
const H = 220
const M = { top: 12, right: 16, bottom: 26, left: 36 }
const PW = W - M.left - M.right
const PH = H - M.top - M.bottom

/** Weekly single-series chart (line or columns), hand-rolled SVG.
 *
 * Hover / arrow keys move a crosshair that snaps to the nearest week and shows a tooltip;
 * every value is also in the data table below the chart. */
export function TimeChart({
  label,
  points,
  kind,
  format,
  valueName,
}: {
  label: string
  points: TimePoint[]
  kind: 'line' | 'column'
  format: (v: number) => string
  valueName: string
}) {
  const [hover, setHover] = useState<number | null>(null)
  const svg = useRef<SVGSVGElement>(null)
  const n = points.length
  const ticks = niceTicks(Math.max(0, ...points.map((p) => p.value ?? 0)), 4, kind === 'column')
  const yMax = ticks[ticks.length - 1]
  const band = PW / n
  const x = (i: number) => M.left + band * (i + 0.5)
  const y = (v: number) => M.top + PH - (v / yMax) * PH
  const year = points.length > 0 && points[0].week.slice(0, 4) !== points[n - 1].week.slice(0, 4)

  const nearest = (e: PointerEvent<SVGSVGElement>) => {
    const rect = svg.current?.getBoundingClientRect()
    if (!rect || rect.width === 0) return
    const vx = ((e.clientX - rect.left) / rect.width) * W
    setHover(Math.min(n - 1, Math.max(0, Math.floor((vx - M.left) / band))))
  }
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    const step = e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 1 : 0
    if (!step) return
    e.preventDefault()
    setHover((h) => Math.min(n - 1, Math.max(0, (h ?? n - 1) + step)))
  }

  const barW = Math.min(24, band - 2)
  const hovered = hover === null ? null : points[hover]
  return (
    <figure className="time-chart">
      <div className="chart-frame">
        <svg
          ref={svg}
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={label}
          tabIndex={0}
          onPointerMove={nearest}
          onPointerLeave={() => setHover(null)}
          onFocus={() => setHover(n - 1)}
          onBlur={() => setHover(null)}
          onKeyDown={onKey}
        >
          {ticks.map((t) => (
            <g key={t} className="tick">
              <line
                className={t === 0 ? 'baseline' : 'grid'}
                x1={M.left}
                x2={W - M.right}
                y1={y(t)}
                y2={y(t)}
              />
              <text x={M.left - 6} y={y(t)} dy="0.32em" textAnchor="end">
                {Number.isInteger(t) ? t : t.toFixed(1)}
              </text>
            </g>
          ))}
          {labelIndices(n).map((i) => (
            <text key={i} className="tick" x={x(i)} y={H - 6} textAnchor="middle">
              {formatDay(points[i].week, year && (i === 0 || i === n - 1))}
            </text>
          ))}
          {hover !== null && (
            <line
              className="crosshair"
              x1={x(hover)}
              x2={x(hover)}
              y1={M.top}
              y2={M.top + PH}
            />
          )}
          {kind === 'line' &&
            segments(points.map((p) => p.value)).map((run) => (
              <path
                key={run[0].i}
                className="series-line"
                d={run.map(({ i, v }, k) => `${k ? 'L' : 'M'}${x(i)},${y(v)}`).join(' ')}
              />
            ))}
          {kind === 'line' &&
            points.map((p, i) =>
              p.value === null ? null : (
                <circle
                  key={p.week}
                  className="series-dot"
                  data-active={hover === i || undefined}
                  cx={x(i)}
                  cy={y(p.value)}
                  r={hover === i ? 5 : 4}
                />
              ),
            )}
          {kind === 'column' &&
            points.map((p, i) => {
              if (!p.value) return null
              const top = y(p.value)
              const h = M.top + PH - top
              const r = Math.min(4, h, barW / 2)
              const l = x(i) - barW / 2
              const base = M.top + PH
              return (
                <path
                  key={p.week}
                  className="series-bar"
                  data-active={hover === i || undefined}
                  d={`M${l},${base} V${top + r} Q${l},${top} ${l + r},${top} H${l + barW - r} Q${l + barW},${top} ${l + barW},${top + r} V${base} Z`}
                />
              )
            })}
        </svg>
        {hovered && hover !== null && (
          <div
            className="chart-tooltip"
            role="status"
            style={{ left: `${(x(hover) / W) * 100}%` }}
            data-side={hover > n / 2 ? 'left' : 'right'}
          >
            <strong>{hovered.value === null ? 'No games' : format(hovered.value)}</strong>
            <span>
              {valueName} · week of {formatDay(hovered.week, true)}
            </span>
            <span>{hovered.detail}</span>
          </div>
        )}
      </div>
      <details className="chart-table">
        <summary>Data table</summary>
        <table>
          <thead>
            <tr>
              <th scope="col">Week of</th>
              <th scope="col">{valueName}</th>
              <th scope="col">Detail</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.week}>
                <td>{formatDay(p.week, true)}</td>
                <td>{p.value === null ? '–' : format(p.value)}</td>
                <td>{p.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  )
}
