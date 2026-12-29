// Vẽ đề IELTS Task 1 từ JSON bằng SVG thuần: biểu đồ (bar / line / pie / table), sơ đồ quy trình, bản đồ.
// Phong cách in đề thi: nền trắng, chữ đen, lưới xám, màu series dịu.

// 8 màu đủ cho 6 đường / 7 phần hình tròn mà không lặp; biểu đồ đường còn khác nhau ở hình điểm
// (như đề in đen trắng) để vẫn phân biệt được khi 2 màu gần nhau.
const SERIES_COLORS = ['#1E3A8A', '#F59E0B', '#10B981', '#DC2626', '#7C3AED', '#0891B2', '#DB2777', '#78716C']
const MARKERS = ['circle', 'square', 'triangle', 'diamond', 'down', 'cross']

function Marker({ kind, x, y, color, r = 4.5, children }) {
  const common = { fill: '#fff', stroke: color, strokeWidth: 2 }
  switch (kind) {
    case 'square': return <rect x={x - r} y={y - r} width={r * 2} height={r * 2} {...common}>{children}</rect>
    case 'triangle': return <polygon points={`${x},${y - r - 1} ${x + r + 1},${y + r} ${x - r - 1},${y + r}`} {...common}>{children}</polygon>
    case 'down': return <polygon points={`${x},${y + r + 1} ${x + r + 1},${y - r} ${x - r - 1},${y - r}`} {...common}>{children}</polygon>
    case 'diamond': return <polygon points={`${x},${y - r - 1} ${x + r + 1},${y} ${x},${y + r + 1} ${x - r - 1},${y}`} {...common}>{children}</polygon>
    case 'cross': return <path d={`M${x - r},${y - r}L${x + r},${y + r}M${x + r},${y - r}L${x - r},${y + r}`} stroke={color} strokeWidth="2.5">{children}</path>
    default: return <circle cx={x} cy={y} r={r} {...common}>{children}</circle>
  }
}
const fmt = v => (Math.abs(v) >= 100 || Number.isInteger(v) ? Math.round(v).toLocaleString('en-US') : v.toFixed(1))

function niceMax(v) {
  if (v <= 0) return 1
  const p = Math.pow(10, Math.floor(Math.log10(v)))
  const n = v / p
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10
  return step * p
}

function Legend({ series, line }) {
  if (series.length < 2) return null
  return (
    <div className="wr-chart-legend">
      {series.map((s, i) => (
        <span key={i}>
          {line ? (
            <svg width="26" height="14" aria-hidden="true">
              <line x1="1" x2="25" y1="7" y2="7" stroke={SERIES_COLORS[i % SERIES_COLORS.length]} strokeWidth="2.5" />
              <Marker kind={MARKERS[i % MARKERS.length]} x={13} y={7} r={3.5} color={SERIES_COLORS[i % SERIES_COLORS.length]} />
            </svg>
          ) : <i style={{ background: SERIES_COLORS[i % SERIES_COLORS.length] }} />}
          {s.name}
        </span>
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
            <Marker key={i} kind={MARKERS[si % MARKERS.length]} x={x} y={yy} color={color}>
              <title>{`${s.name ? s.name + ' – ' : ''}${chart.labels[i]}: ${fmt(s.values[i])} ${chart.unit}`}</title>
            </Marker>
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

// ─── Sơ đồ quy trình & bản đồ ────────────────────────────────────────────────

function wrap(text, max) {
  const lines = []
  let cur = ''
  for (const w of String(text).split(/\s+/)) {
    if (cur && (cur + ' ' + w).length > max) { lines.push(cur); cur = w } else cur = cur ? cur + ' ' + w : w
  }
  if (cur) lines.push(cur)
  return lines
}

// điểm trên cạnh hình chữ nhật (tâm c, nửa rộng hw, nửa cao hh) theo hướng (dx, dy)
function edge(c, hw, hh, dx, dy, pad = 6) {
  const t = Math.min(dx ? (hw + pad) / Math.abs(dx) : Infinity, dy ? (hh + pad) / Math.abs(dy) : Infinity)
  return [c[0] + dx * t, c[1] + dy * t]
}

function ProcessDiagram({ chart }) {
  const st = chart.stages || []
  const n = st.length
  const BW = 150
  const texts = st.map(s => ({ lines: wrap(s.label, 19).slice(0, 3), note: s.note ? wrap(s.note, 23).slice(0, 2) : [] }))
  const BH = Math.max(86, ...texts.map(t => t.lines.length * 15 + t.note.length * 13 + 30))
  let W, H, pos
  if (chart.cyclical) {
    const rx = n <= 6 ? 250 : 300, ry = n <= 6 ? 160 : 190
    W = rx * 2 + BW + 20; H = ry * 2 + BH + 20
    pos = st.map((_, i) => {
      const a = -Math.PI / 2 + (i / n) * Math.PI * 2
      return [W / 2 + rx * Math.cos(a), H / 2 + ry * Math.sin(a)]
    })
  } else {
    // xếp hình rắn: hàng 1 trái → phải, hàng 2 phải → trái…
    const cols = n <= 6 ? 3 : 4, GX = 48, GY = 46
    const rows = Math.ceil(n / cols)
    W = cols * BW + (cols - 1) * GX + 20; H = rows * BH + (rows - 1) * GY + 20
    pos = st.map((_, i) => {
      const r = Math.floor(i / cols), c0 = i % cols, c = r % 2 ? cols - 1 - c0 : c0
      return [10 + c * (BW + GX) + BW / 2, 10 + r * (BH + GY) + BH / 2]
    })
  }
  const links = st.map((_, i) => [i, i + 1]).filter(([, j]) => j < n || chart.cyclical).map(([i, j]) => [i, j % n])
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="wr-chart-svg wr-diagram-svg" role="img" aria-label={chart.title}>
      <defs>
        <marker id="wr-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill="#334155" />
        </marker>
      </defs>
      {links.map(([i, j]) => {
        const a = pos[i], b = pos[j], dx = b[0] - a[0], dy = b[1] - a[1], len = Math.hypot(dx, dy) || 1
        const p0 = edge(a, BW / 2, BH / 2, dx / len, dy / len), p1 = edge(b, BW / 2, BH / 2, -dx / len, -dy / len)
        return <line key={i} x1={p0[0]} y1={p0[1]} x2={p1[0]} y2={p1[1]} stroke="#334155" strokeWidth="2" markerEnd="url(#wr-arrow)" />
      })}
      {st.map((s, i) => {
        const [cx, cy] = pos[i]
        const { lines, note } = texts[i]
        const top = cy - ((lines.length - 1) * 15 + note.length * 13) / 2
        return (
          <g key={i}>
            <rect x={cx - BW / 2} y={cy - BH / 2} width={BW} height={BH} rx="10" fill="#F8FAFC" stroke="#1E3A8A" strokeWidth="1.5" />
            <circle cx={cx - BW / 2 + 2} cy={cy - BH / 2 + 2} r="12" fill="#1E3A8A" />
            <text x={cx - BW / 2 + 2} y={cy - BH / 2 + 6.5} textAnchor="middle" fontSize="12" fontWeight="700" fill="#fff">{i + 1}</text>
            {lines.map((l, k) => (
              <text key={k} x={cx} y={top + k * 15 + 4} textAnchor="middle" fontSize="12.5" fontWeight="600" fill="#0F172A">{l}</text>
            ))}
            {note.map((l, k) => (
              <text key={`n${k}`} x={cx} y={top + lines.length * 15 + k * 13 + 3} textAnchor="middle" fontSize="11" fontStyle="italic" fill="#B45309">{l}</text>
            ))}
          </g>
        )
      })}
    </svg>
  )
}

const KIND_STYLE = {
  building: ['#CBD5E1', '#475569'], housing: ['#FDE68A', '#B45309'], shop: ['#FBCFE8', '#BE185D'],
  school: ['#DDD6FE', '#6D28D9'], hospital: ['#FECACA', '#B91C1C'], park: ['#BBF7D0', '#15803D'],
  trees: ['url(#wr-trees)', '#15803D'], farmland: ['url(#wr-farm)', '#A16207'], water: ['url(#wr-water)', '#1D4ED8'],
  road: ['#A8A29E', '#78716C'], path: ['#E7E5E4', '#A8A29E'], carpark: ['#E5E7EB', '#6B7280'],
  sports: ['#A7F3D0', '#047857'], beach: ['#FEF9C3', '#CA8A04'],
}

function MapPanel({ map, grid }) {
  const [GW, GH] = grid || [10, 7]
  const C = 42, TOP = 30
  const W = GW * C, H = GH * C + TOP
  return (
    <svg viewBox={`0 0 ${W + 2} ${H + 2}`} className="wr-chart-svg wr-map-svg" role="img" aria-label={map.name}>
      <defs>
        <pattern id="wr-trees" width="14" height="14" patternUnits="userSpaceOnUse">
          <rect width="14" height="14" fill="#DCFCE7" /><circle cx="7" cy="7" r="4.5" fill="#4ADE80" stroke="#15803D" strokeWidth=".8" />
        </pattern>
        <pattern id="wr-farm" width="10" height="10" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="10" height="10" fill="#FEF3C7" /><line x1="0" y1="0" x2="0" y2="10" stroke="#D97706" strokeWidth="1.2" opacity=".55" />
        </pattern>
        <pattern id="wr-water" width="24" height="10" patternUnits="userSpaceOnUse">
          <rect width="24" height="10" fill="#BFDBFE" /><path d="M0,6 q6,-4 12,0 t12,0" fill="none" stroke="#3B82F6" strokeWidth="1" />
        </pattern>
      </defs>
      <text x="2" y="19" fontSize="15" fontWeight="700" fill="#0F172A">{map.name}</text>
      <g transform={`translate(${W - 18}, 15)`}>
        <path d="M0,-12 L5,4 L0,1 L-5,4 z" fill="#0F172A" />
        <text x="0" y="14" textAnchor="middle" fontSize="9" fontWeight="700" fill="#0F172A">N</text>
      </g>
      <rect x="1" y={TOP + 1} width={W} height={GH * C} fill="#FAFAF5" stroke="#334155" strokeWidth="1.5" />
      {map.features.map((f, i) => {
        const [fill, stroke] = KIND_STYLE[f.kind] || KIND_STYLE.building
        const x = 1 + f.x * C, y = TOP + 1 + f.y * C, w = f.w * C, h = f.h * C
        const linear = f.kind === 'road' || f.kind === 'path'
        const vertical = linear && h > w
        const fs = Math.min(w, h) < C * 1.5 ? 10 : 11.5
        const lines = linear ? [f.label] : wrap(f.label, Math.max(5, Math.floor(w / (fs * 0.58)))).slice(0, Math.max(1, Math.floor(h / (fs + 3))))
        const cx = x + w / 2, cy = y + h / 2
        return (
          <g key={i}>
            <rect x={x + (linear ? 0 : 2)} y={y + (linear ? 0 : 2)} width={w - (linear ? 0 : 4)} height={h - (linear ? 0 : 4)}
              rx={linear ? 0 : 4} fill={fill} stroke={linear ? 'none' : stroke} strokeWidth="1.2" />
            {f.kind === 'road' && (vertical
              ? <line x1={cx} x2={cx} y1={y} y2={y + h} stroke="#fff" strokeWidth="1.5" strokeDasharray="7 6" />
              : <line x1={x} x2={x + w} y1={cy} y2={cy} stroke="#fff" strokeWidth="1.5" strokeDasharray="7 6" />)}
            {f.kind === 'path' && <rect x={x} y={y} width={w} height={h} fill="none" stroke={stroke} strokeDasharray="4 3" />}
            <g transform={vertical ? `rotate(-90 ${cx} ${cy})` : undefined}>
              {lines.map((l, k) => (
                <text key={k} x={cx} y={cy + (k - (lines.length - 1) / 2) * (fs + 2) + fs * 0.36} textAnchor="middle"
                  fontSize={fs} fontWeight="600" fill="#0F172A"
                  style={{ paintOrder: 'stroke', stroke: linear ? fill : 'rgba(255,255,255,.85)', strokeWidth: 3 }}>{l}</text>
              ))}
            </g>
          </g>
        )
      })}
    </svg>
  )
}

function MapDiagram({ chart }) {
  return (
    <div className="wr-maps">
      {(chart.maps || []).map((m, i) => <div key={i} className="wr-map"><MapPanel map={m} grid={chart.grid} /></div>)}
    </div>
  )
}

export default function WritingChart({ chart }) {
  if (!chart) return null
  if (chart.type === 'mixed') {     // biểu đồ kết hợp: 2 biểu đồ xếp liền nhau như đề thật
    return (
      <div className="wr-chart-mixed">
        {chart.title && <div className="wr-chart-title">{chart.title}</div>}
        {(chart.charts || []).map((c, i) => <WritingChart key={i} chart={c} />)}
      </div>
    )
  }
  const Body = { bar: BarChart, line: LineChart, pie: PieChart, table: TableChart, process: ProcessDiagram, map: MapDiagram }[chart.type] || BarChart
  const legend = chart.type === 'bar' || chart.type === 'line'
  return (
    <figure className="wr-chart">
      {chart.title && <figcaption className="wr-chart-title">{chart.title}</figcaption>}
      <Body chart={chart} />
      {legend && <Legend series={chart.series} line={chart.type === 'line'} />}
    </figure>
  )
}
