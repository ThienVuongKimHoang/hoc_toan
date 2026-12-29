// Sơ đồ dán nhãn (Diagram labelling) dùng chung cho Reading và Listening — khớp label_diagram.py ở server.
// parts: [{ id, r, c, shape, label, n? }] — label có "______" là chỗ trống, n = số câu hỏi.
// links: [[idA, idB], …] — mũi tên từ A sang B (dòng nước, khí, dây…).

const CW = 176, CH = 128          // kích thước 1 ô lưới
const SW = 104, SH = 58           // khung hình của bộ phận
const GAP = '______'
const INK = '#1E3A8A', FILL = '#EEF2FF', FILL_Q = '#FEF3C7'

function wrap(text, max) {
  const out = []
  let cur = ''
  for (const w of text.split(/\s+/).filter(Boolean)) {
    if (cur && (cur + ' ' + w).length > max) { out.push(cur); cur = w } else cur = cur ? `${cur} ${w}` : w
  }
  if (cur) out.push(cur)
  return out.slice(0, 3)
}

function Shape({ shape, cx, cy, fill }) {
  const x = cx - SW / 2, y = cy - SH / 2
  const p = { fill, stroke: INK, strokeWidth: 1.8 }
  switch (shape) {
    case 'round': return <rect x={x} y={y} width={SW} height={SH} rx={18} {...p} />
    case 'circle': return <circle cx={cx} cy={cy} r={SH / 2} {...p} />
    case 'tank': return (
      <g>
        <path d={`M${x + 18} ${y + 8} v${SH - 16} a${SW / 2 - 18} 8 0 0 0 ${SW - 36} 0 v${-(SH - 16)}`} {...p} />
        <ellipse cx={cx} cy={y + 8} rx={SW / 2 - 18} ry={8} {...p} />
      </g>
    )
    case 'triangle': return <polygon points={`${cx},${y} ${x + SW - 12},${y + SH} ${x + 12},${y + SH}`} {...p} />
    case 'pipe': return <rect x={x} y={cy - 9} width={SW} height={18} rx={9} {...p} />
    case 'panel': return <polygon points={`${x + 20},${y + 6} ${x + SW},${y + 6} ${x + SW - 20},${y + SH - 6} ${x},${y + SH - 6}`} {...p} />
    case 'cloud': return (
      <path d={`M${x + 22} ${y + SH - 8} a16 16 0 0 1 4 -30 a22 22 0 0 1 40 -6 a18 18 0 0 1 26 14 a14 14 0 0 1 -4 22 z`} {...p} />
    )
    default: return <rect x={x} y={y} width={SW} height={SH} rx={4} {...p} />
  }
}

// điểm trên mép khung hình theo hướng (dx, dy) từ tâm — để mũi tên không đè lên hình
function edge(cx, cy, dx, dy) {
  const hw = SW / 2 + 4, hh = SH / 2 + 4
  const k = Math.min(dx ? hw / Math.abs(dx) : Infinity, dy ? hh / Math.abs(dy) : Infinity)
  return [cx + dx * k, cy + dy * k]
}

export default function LabelDiagram({ title, parts, links = [], review = false, answers = {} }) {
  if (!parts?.length) return null
  const rows = Math.max(...parts.map(p => p.r)) + 1
  const cols = Math.max(...parts.map(p => p.c)) + 1
  const W = cols * CW, H = rows * CH + 8
  const center = p => [p.c * CW + CW / 2, p.r * CH + 12 + SH / 2]
  const byId = Object.fromEntries(parts.map(p => [p.id, p]))
  return (
    <figure className="ldg">
      {title && <figcaption className="ldg-title">{title}</figcaption>}
      <svg viewBox={`0 0 ${W} ${H}`} className="ldg-svg" role="img" aria-label={title || 'Diagram'}>
        <defs>
          <marker id="ldg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0 0 L10 5 L0 10 z" fill={INK} />
          </marker>
        </defs>
        {links.map(([a, b], i) => {
          const A = byId[a], B = byId[b]
          if (!A || !B) return null
          const [ax, ay] = center(A), [bx, by] = center(B)
          const len = Math.hypot(bx - ax, by - ay) || 1
          const [x1, y1] = edge(ax, ay, (bx - ax) / len, (by - ay) / len)
          const [x2, y2] = edge(bx, by, (ax - bx) / len, (ay - by) / len)
          return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke={INK} strokeWidth="1.8" markerEnd="url(#ldg-arrow)" />
        })}
        {parts.map(p => {
          const [cx, cy] = center(p)
          const gap = p.label.includes(GAP)
          const shown = review && gap && answers[p.n] ? p.label.replace(GAP, answers[p.n]) : p.label.replace(GAP, '…………')
          const lines = wrap(shown, 22)
          const ty = cy + SH / 2 + 18
          return (
            <g key={p.id}>
              <Shape shape={p.shape} cx={cx} cy={cy} fill={gap ? FILL_Q : FILL} />
              {gap && p.n != null && (
                <g>
                  <circle cx={cx} cy={cy} r="13" fill={INK} />
                  <text x={cx} y={cy + 5} textAnchor="middle" fontSize="14" fontWeight="800" fill="#fff">{p.n}</text>
                </g>
              )}
              {lines.map((l, k) => (
                <text key={k} x={cx} y={ty + k * 15} textAnchor="middle" fontSize="13"
                  fontWeight={gap ? 700 : 500} fill={gap ? '#92400E' : '#0F172A'}>{l}</text>
              ))}
            </g>
          )
        })}
      </svg>
    </figure>
  )
}
