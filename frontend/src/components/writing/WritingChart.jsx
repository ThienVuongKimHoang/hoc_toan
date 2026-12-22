// Vẽ biểu đồ đề IELTS Task 1 từ số liệu JSON (bar / line / pie / table) bằng SVG thuần.
// Phong cách in đề thi: nền trắng, chữ đen, lưới xám, màu series dịu.

const SERIES_COLORS = ['#1E3A8A', '#F59E0B', '#10B981', '#DC2626', '#7C3AED']
const fmt = v => (Math.abs(v) >= 100 || Number.isInteger(v) ? Math.round(v).toLocaleString('en-US') : v.toFixed(1))

function niceMax(v) {
  if (v <= 0) return 1
  const p = Math.pow(10, Math.floor(Math.log10(v)))
  const n = v / p
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10
  return step * p
}

function Legend({ series }) {
  if (series.length < 2) return null
  return (
    <div className="wr-chart-legend">
      {series.map((s, i) => (
        <span key={i}><i style={{ background: SERIES_COLORS[i % SERIES_COLORS.length] }} />{s.name}</span>
      ))}
    </div>
  )
}

function Axes({ chart, render }) {
  const W = 640, H = 340, L = 56, R = 16, T = 16, B = 56
  const all = chart.series.flatMap(s => s.values)
  const max = niceMax(Math.max(...all, 0) * 1.05)
  const ticks = Array.from({ length: 6 }, (_, i) => (max / 5) * i)
  const pw = W - L - R, ph = H - T - B
  const y = v => T + ph - (v / max) * ph
  const n = chart.labels.length
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="wr-chart-svg" role="img" aria-label={chart.title}>
      {ticks.map((t, i) => (
        <g key={i}>
          <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke="#E2E8F0" />
          <text x={L - 8} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#475569">{fmt(t)}</text>
        </g>
      ))}
      <line x1={L} x2={W - R} y1={T + ph} y2={T + ph} stroke="#334155" />
      {chart.labels.map((lb, i) => (
        <text key={i} x={L + (pw / n) * (i + 0.5)} y={T + ph + 18} textAnchor="middle" fontSize="11" fill="#0F172A">
          {lb.length > 14 ? lb.slice(0, 13) + '…' : lb}
        </text>
      ))}
      {chart.xLabel && <text x={L + pw / 2} y={H - 8} textAnchor="middle" fontSize="12" fill="#475569">{chart.xLabel}</text>}
      {chart.unit && <text x={14} y={T + ph / 2} transform={`rotate(-90 14 ${T + ph / 2})`} textAnchor="middle" fontSize="12" fill="#475569">{chart.unit}</text>}
      {render({ L, T, pw, ph, y, n })}
    </svg>
  )
}

function BarChart({ chart }) {
  return (
    <Axes chart={chart} render={({ L, pw, y, n, T, ph }) => {
      const group = pw / n, k = chart.series.length
      const bw = Math.min(36, (group * 0.75) / k)
      return chart.series.map((s, si) => s.values.map((v, i) => {
        const x = L + group * i + (group - bw * k) / 2 + bw * si
        return (
          <rect key={`${si}-${i}`} x={x} y={y(v)} width={bw - 2} height={T + ph - y(v)}
            fill={SERIES_COLORS[si % SERIES_COLORS.length]} rx="2">
            <title>{`${s.name ? s.name + ' – ' : ''}${chart.labels[i]}: ${fmt(v)} ${chart.unit}`}</title>
          </rect>
        )
      }))
    }} />
  )
}

function LineChart({ chart }) {
  return (
    <Axes chart={chart} render={({ L, pw, y, n }) => chart.series.map((s, si) => {
      const pts = s.values.map((v, i) => [L + (pw / n) * (i + 0.5), y(v)])
      const color = SERIES_COLORS[si % SERIES_COLORS.length]
      return (
        <g key={si}>
          <polyline points={pts.map(p => p.join(',')).join(' ')} fill="none" stroke={color} strokeWidth="2.5" />
          {pts.map(([x, yy], i) => (
            <circle key={i} cx={x} cy={yy} r="4" fill="#fff" stroke={color} strokeWidth="2">
              <title>{`${s.name ? s.name + ' – ' : ''}${chart.labels[i]}: ${fmt(s.values[i])} ${chart.unit}`}</title>
            </circle>
          ))}
        </g>
      )
    })} />
  )
}

function Pie({ labels, values, title }) {
  const total = values.reduce((a, b) => a + b, 0) || 1
  const R = 110, cx = 130, cy = 130
  let acc = 0
  return (
    <div className="wr-pie">
      {title && <div className="wr-pie-title">{title}</div>}
      <svg viewBox="0 0 260 260" className="wr-chart-svg wr-chart-svg--pie">
        {values.map((v, i) => {
          const a0 = (acc / total) * Math.PI * 2 - Math.PI / 2
          acc += v
          const a1 = (acc / total) * Math.PI * 2 - Math.PI / 2
          const large = a1 - a0 > Math.PI ? 1 : 0
          const p0 = [cx + R * Math.cos(a0), cy + R * Math.sin(a0)]
          const p1 = [cx + R * Math.cos(a1), cy + R * Math.sin(a1)]
          const mid = (a0 + a1) / 2
          const pct = Math.round((v / total) * 100)
          return (
            <g key={i}>
              <path d={`M${cx},${cy} L${p0} A${R},${R} 0 ${large} 1 ${p1} Z`} fill={SERIES_COLORS[i % SERIES_COLORS.length]} stroke="#fff" strokeWidth="2" />
              {pct >= 5 && (
                <text x={cx + R * 0.65 * Math.cos(mid)} y={cy + R * 0.65 * Math.sin(mid) + 4} textAnchor="middle" fontSize="13" fontWeight="700" fill="#fff">{pct}%</text>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )
}

function PieChart({ chart }) {
  return (
    <>
      <div className="wr-pies">
        {chart.series.map((s, i) => <Pie key={i} labels={chart.labels} values={s.values} title={chart.series.length > 1 ? s.name : ''} />)}
      </div>
      <div className="wr-chart-legend">
        {chart.labels.map((l, i) => <span key={i}><i style={{ background: SERIES_COLORS[i % SERIES_COLORS.length] }} />{l}</span>)}
      </div>
    </>
  )
}

function TableChart({ chart }) {
  return (
    <div className="wr-table-wrap">
      <table className="wr-table">
        <thead>
          <tr><th>{chart.xLabel}</th>{chart.series.map((s, i) => <th key={i}>{s.name}</th>)}</tr>
        </thead>
        <tbody>
          {chart.labels.map((l, i) => (
            <tr key={i}><td>{l}</td>{chart.series.map((s, si) => <td key={si}>{fmt(s.values[i])}</td>)}</tr>
          ))}
        </tbody>
      </table>
      {chart.unit && <div className="wr-table-unit">Đơn vị: {chart.unit}</div>}
    </div>
  )
}

export default function WritingChart({ chart }) {
  if (!chart) return null
  const Body = { bar: BarChart, line: LineChart, pie: PieChart, table: TableChart }[chart.type] || BarChart
  return (
    <figure className="wr-chart">
      {chart.title && <figcaption className="wr-chart-title">{chart.title}</figcaption>}
      <Body chart={chart} />
      {chart.type !== 'pie' && chart.type !== 'table' && <Legend series={chart.series} />}
    </figure>
  )
}
