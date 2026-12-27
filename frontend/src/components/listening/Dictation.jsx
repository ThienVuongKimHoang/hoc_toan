import { useEffect, useRef, useState } from 'react'
import * as ls from '../../store/listeningStore.js'
import { blockReload } from '../../realtime/reloadGuard.js'

// Bé luyện chép chính tả: nghe 1 câu → gõ lại. Mỗi bộ 10 câu, Band 5 → 8 (khớp dictation_practice.LEVELS).
// Câu gốc chỉ hiện sau khi nộp; chấm bằng code từng từ (không tính hoa/thường, dấu câu, Anh/Mỹ, số chữ/số).

export const DICTATION_LEVELS = [
  ['b5', 'Band 5', 'Câu ngắn 6–10 từ, từ thông dụng, đọc chậm, nghe 4 lần'],
  ['b6', 'Band 6', '10–15 từ, có số, ngày giờ, tên riêng, nghe 3 lần'],
  ['b7', 'Band 7', '14–20 từ, từ học thuật, nối âm, nhiều giọng, nghe 3 lần'],
  ['b8', 'Band 8', '18–28 từ, từ ít gặp, câu phức, đọc nhanh, nghe 2 lần'],
]
const LEVEL_LABEL = Object.fromEntries(DICTATION_LEVELS.map(([k, l]) => [k, l]))
const KIND = { spelling: 'chính tả', ending: 'thiếu/thừa đuôi -s, -ed', mishear: 'nghe nhầm' }

const Spinner = () => <span className="wr-spinner" aria-hidden="true" />
const fmtDt = iso => iso ? new Date(iso).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''
const Svg = ({ size = 16, children }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>
)
const IcPlay = s => <Svg size={s}><polygon points="6 4 20 12 6 20 6 4" fill="currentColor" /></Svg>
const IcSlow = s => <Svg size={s}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></Svg>
const IcBack = s => <Svg size={s}><path d="M19 12H5M12 19l-7-7 7-7" /></Svg>
const IcTrash = s => <Svg size={s}><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6" /></Svg>
const IcPen = s => <Svg size={s}><path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" /></Svg>
const IcArrow = s => <Svg size={s}><path d="M5 12h14M12 5l7 7-7 7" /></Svg>

const accClass = a => a >= 95 ? 'hi' : a >= 75 ? 'mid' : 'lo'
const AccChip = ({ value }) => value == null ? null : <span className={`dc-acc dc-acc--${accClass(value)}`}>{value}%</span>

/* ─── Thẻ tạo bộ ─── */
export function DictationCard({ disabled, onCreated }) {
  const [level, setLevel] = useState(() => localStorage.getItem('dictation_level') || 'b6')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => (busy ? blockReload('dictation-generate') : undefined), [busy])

  const create = async () => {
    setBusy(true); setError('')
    try {
      onCreated(await ls.createDictation(level))
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="dc-card">
      <div className="dc-card-head">
        <span className="dc-card-icon">{IcPen(22)}</span>
        <div>
          <h2>Bé luyện chép chính tả</h2>
          <p>Nghe từng câu rồi gõ lại đúng từng chữ. Mỗi bộ 10 câu, mỗi câu được nghe giới hạn số lần.
            Gõ xong mới hiện câu gốc, chỉ rõ từ nào sai chính tả, thiếu đuôi -s/-ed hay nghe nhầm.</p>
        </div>
      </div>
      <div className="dc-levels">
        {DICTATION_LEVELS.map(([k, label, desc]) => (
          <button key={k} type="button" disabled={busy || disabled} className={`dc-level${level === k ? ' on' : ''}`}
            onClick={() => { setLevel(k); localStorage.setItem('dictation_level', k) }}>
            <b>{label}</b><small>{desc}</small>
          </button>
        ))}
      </div>
      <button className="wr-btn wr-btn--primary" disabled={busy || disabled} onClick={create}>
        {busy ? <><Spinner /> Đang soạn câu và thu giọng đọc… (~30 giây)</> : 'Tạo bộ chép chính tả'}
      </button>
      {error && <div className="wr-error">{error}</div>}
    </section>
  )
}

/* ─── Danh sách bộ đã làm ─── */
export function DictationList({ list, onOpen, onDelete }) {
  if (!list?.length) return null
  return (
    <section className="wr-history">
      <h3>Bộ chép chính tả</h3>
      <ul>
        {list.map(s => (
          <li key={s.id} className="wr-history-item">
            <button className="wr-history-main" onClick={() => onOpen(s.id)}>
              <span className="wr-tag dc-tag">{LEVEL_LABEL[s.level] || s.level}</span>
              <span className="wr-history-text">
                <strong style={{ textTransform: 'none' }}>Chép chính tả · {s.itemCount} câu</strong>
                <span>{fmtDt(s.createdAt)}</span>
              </span>
              <span className="wr-history-meta">
                <span>{s.done}/{s.itemCount} câu</span>
                <AccChip value={s.accuracy} />
              </span>
            </button>
            <button className="wr-icon-btn" title="Xoá bộ này" onClick={() => onDelete(s.id)}>{IcTrash(16)}</button>
          </li>
        ))}
      </ul>
    </section>
  )
}

/* ─── Làm 1 bộ ─── */
export function DictationView({ id, initial, onClose }) {
  const [set, setSet] = useState(initial || null)
  const [error, setError] = useState('')
  const [active, setActive] = useState(null)
  const [drafts, setDrafts] = useState({})
  const [plays, setPlays] = useState({})               // itemId → số lần đã nghe (trước khi nộp)
  const [busy, setBusy] = useState(false)
  const urls = useRef({})

  useEffect(() => {
    let alive = true
    const apply = s => {
      if (!alive) return
      setSet(s)
      const done = new Set(s.attempts.map(a => a.itemId))
      setActive(a => a ?? (s.data.items.find(i => !done.has(i.id)) || s.data.items[0])?.id)
    }
    if (initial) apply(initial)
    else ls.getDictation(id).then(apply).catch(e => setError(e.message))
    return () => { alive = false }
  }, [id])   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => Object.values(urls.current).forEach(u => URL.revokeObjectURL(u)), [])

  const dirty = busy || Object.values(drafts).some(v => v.trim())
  useEffect(() => (dirty ? blockReload('dictation-practice') : undefined), [dirty])

  if (error) return (
    <div className="wr-page"><div className="wr-container">
      <button className="wr-back" onClick={onClose}>{IcBack(16)} Quay lại</button>
      <div className="wr-error">{error}</div>
    </div></div>
  )
  if (!set) return <div className="wr-page"><div className="wr-container wr-muted"><Spinner /> Đang tải…</div></div>

  const items = set.data.items
  const byItem = {}
  for (const a of set.attempts) (byItem[a.itemId] ||= []).push(a)
  const idx = Math.max(0, items.findIndex(i => i.id === active))
  const item = items[idx]
  const next = items.slice(idx + 1).find(i => !byItem[i.id]) || items[idx + 1]
  const doneCount = Object.keys(byItem).length
  const firsts = Object.values(byItem).map(a => a[0].result.accuracy)
  const avg = firsts.length ? Math.round(firsts.reduce((x, y) => x + y, 0) / firsts.length) : null

  const getUrl = async itemId => {
    if (!urls.current[itemId]) urls.current[itemId] = await ls.fetchDictationAudio(set.id, itemId)
    return urls.current[itemId]
  }

  return (
    <div className="wr-page">
      <div className="wr-container wr-container--wide" data-vocab-select>
        <button className="wr-back" onClick={onClose}>{IcBack(16)} Danh sách</button>
        <div className="wr-prompt-head">
          <span className="wr-tag dc-tag">Bé luyện chép chính tả · {LEVEL_LABEL[set.data.level]}</span>
          <span className="wr-muted-sm">{doneCount}/{items.length} câu</span>
          {avg != null && <span className="wr-muted-sm">Độ chính xác trung bình (lần đầu): <AccChip value={avg} /></span>}
        </div>
        <div className="wr-sentence">
          <ol className="wr-steps">
            {items.map((it, i) => {
              const first = byItem[it.id]?.[0]
              return (
                <li key={it.id}>
                  <button className={`wr-step ${it.id === item.id ? 'active' : ''} ${first ? 'done' : ''}`} onClick={() => setActive(it.id)}>
                    <span className="wr-step-num">{i + 1}</span>
                    <span className="wr-step-label">Câu {i + 1}<small>{it.words ?? it.text?.split(/\s+/).length} từ</small></span>
                    {first && <AccChip value={first.result.accuracy} />}
                  </button>
                </li>
              )
            })}
          </ol>
          <ItemPanel key={item.id} set={set} item={item} n={idx + 1} history={byItem[item.id] || []}
            draft={drafts[item.id] ?? ''} setDraft={v => setDrafts(d => ({ ...d, [item.id]: v }))}
            played={plays[item.id] || 0} onPlayed={() => setPlays(p => ({ ...p, [item.id]: (p[item.id] || 0) + 1 }))}
            getUrl={getUrl} busy={busy}
            onCheck={async text => {
              setBusy(true)
              try {
                const s = await ls.checkDictation(set.id, item.id, text, plays[item.id] || 0)
                setSet(s); setDrafts(d => ({ ...d, [item.id]: '' }))
              } finally { setBusy(false) }
            }}
            onNext={next && next.id !== item.id ? () => setActive(next.id) : null} />
        </div>
      </div>
    </div>
  )
}

function ItemPanel({ set, item, n, history, draft, setDraft, played, onPlayed, getUrl, busy, onCheck, onNext }) {
  const audio = useRef(null)
  const input = useRef(null)
  const [playing, setPlaying] = useState(false)
  const [error, setError] = useState('')
  const checked = history.length > 0
  const limit = set.data.plays || 3
  const left = checked ? Infinity : limit - played
  const canSlow = checked || set.data.slow

  useEffect(() => { input.current?.focus() }, [])
  useEffect(() => () => audio.current?.pause(), [])

  const play = async (slow = false) => {
    if (playing || left <= 0) return
    setError('')
    try {
      const url = await getUrl(item.id)
      const a = audio.current || (audio.current = new Audio())
      a.src = url
      a.playbackRate = slow ? 0.75 : 1
      a.preservesPitch = true
      a.onended = () => setPlaying(false)
      setPlaying(true)
      if (!checked) onPlayed()
      await a.play()
    } catch (e) {
      setPlaying(false); setError(e.message)
    }
    input.current?.focus()
  }

  const submit = async () => {
    if (!draft.trim() || busy) return
    setError('')
    try { await onCheck(draft.trim()) } catch (e) { setError(e.message) }
  }

  const latest = history.at(-1)
  return (
    <div className="wr-step-panel">
      <div className="wr-step-head">
        <span className="wr-step-count">Câu {n}/{set.data.items.length}</span>
        <h3>Nghe và chép lại câu</h3>
        <p>{checked ? 'Đã nộp — nghe lại thoải mái, có thể gõ lại để luyện thêm.' : <>Câu có <b>{item.words}</b> từ. Bấm nghe rồi gõ lại đúng từng chữ (không cần lo hoa/thường, dấu câu). Esc để nghe lại, Enter để nộp.</>}</p>
      </div>

      <div className="dc-player">
        <button className="dc-play" disabled={playing || left <= 0} onClick={() => play(false)}>
          {playing ? <Spinner /> : IcPlay(20)} {played === 0 && !checked ? 'Nghe câu' : 'Nghe lại'}
        </button>
        {canSlow && (
          <button className="wr-btn wr-btn--ghost" disabled={playing || left <= 0} onClick={() => play(true)}>{IcSlow(15)} Nghe chậm</button>
        )}
        <span className={`dc-left${left <= 1 && !checked ? ' warn' : ''}`}>
          {checked ? 'Nghe không giới hạn' : left > 0 ? `Còn ${left}/${limit} lần nghe` : 'Hết lượt nghe — gõ những gì bạn nhớ rồi nộp'}
        </span>
      </div>

      <div className="wr-compose">
        <textarea ref={input} value={draft} rows={2} disabled={busy} spellCheck={false} autoCorrect="off" autoCapitalize="off"
          placeholder={checked ? 'Gõ lại để luyện thêm…' : 'Gõ câu bạn nghe được…'}
          onChange={e => setDraft(e.target.value.replace(/\n/g, ' '))}
          onKeyDown={e => {
            if (e.key === 'Enter') { e.preventDefault(); submit() }
            if (e.key === 'Escape') { e.preventDefault(); play(false) }
          }} />
        <div className="wr-compose-bar">
          <span className="wr-muted-sm">Tắt tự sửa chính tả của trình duyệt để luyện thật</span>
          <button className="wr-btn wr-btn--primary" disabled={busy || !draft.trim()} onClick={submit}>
            {busy ? <><Spinner /> Đang chấm…</> : 'Nộp câu này'}
          </button>
        </div>
        {error && <div className="wr-error">{error}</div>}
      </div>

      {latest && <Result attempt={latest} first={history[0]} item={item} onNext={onNext} />}

      {history.length > 1 && (
        <details className="wr-past">
          <summary>Các lần gõ trước ({history.length - 1})</summary>
          <ul>
            {history.slice(0, -1).reverse().map(a => (
              <li key={a.id}><AccChip value={a.result.accuracy} /> <span>{a.text}</span> <span className="wr-muted-sm">{fmtDt(a.createdAt)}</span></li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}

function Result({ attempt, first, item, onNext }) {
  const r = attempt.result
  const errs = r.ops.filter(o => o.op !== 'ok')
  return (
    <div className="wr-result">
      <div className="wr-result-head">
        <span className={`dc-big dc-acc--${accClass(r.accuracy)}`}>{r.accuracy}%</span>
        <div>
          <div className="wr-result-title">{r.perfect ? 'Chính xác hoàn toàn!' : `Đúng ${r.correct}/${r.total} từ`}</div>
          <div className="wr-result-verdict">
            {r.perfect ? 'Không sai chữ nào.' : [
              r.spelling ? `${r.spelling} lỗi chính tả` : '',
              r.ending ? `${r.ending} lỗi đuôi -s/-ed` : '',
              r.mishear ? `${r.mishear} từ nghe nhầm / bỏ sót` : '',
              r.extra ? `${r.extra} từ thừa` : '',
            ].filter(Boolean).join(' · ')}
            {first && first.id !== attempt.id && <> · Lần đầu: {first.result.accuracy}%</>}
            {r.plays ? <> · Đã nghe {r.plays} lần</> : null}
          </div>
        </div>
      </div>

      <div className="wr-result-block">
        <h4>So từng từ {errs.length > 0 && <span className="wr-muted-sm">— xanh: đúng · đỏ: bạn gõ sai · cam: bạn bỏ sót · gạch: từ thừa</span>}</h4>
        <p className="dc-diff">
          {r.ops.map((o, i) => o.op === 'ok' ? <span key={i} className="dc-w ok">{o.word}</span>
            : o.op === 'wrong' ? <span key={i} className="dc-w bad" title={KIND[o.kind]}><s>{o.given}</s><b>{o.word}</b><small>{KIND[o.kind]}</small></span>
              : o.op === 'missing' ? <span key={i} className="dc-w miss" title="bạn bỏ sót"><b>{o.word}</b></span>
                : <span key={i} className="dc-w extra" title="từ thừa"><s>{o.given}</s></span>)}
        </p>
      </div>

      <div className="wr-result-block wr-sample">
        <h4>Câu gốc</h4>
        <p>{item.text}</p>
        {item.vietnamese && <p className="dc-vi">{item.vietnamese}</p>}
      </div>
      {item.tricky?.length > 0 && (
        <div className="wr-result-block">
          <h4>Chỗ dễ nghe nhầm</h4>
          <ul className="wr-tips">{item.tricky.map((t, i) => <li key={i}><b>{t.chunk}</b> — {t.why}</li>)}</ul>
        </div>
      )}
      <div className="wr-result-foot">
        <span className="wr-muted-sm">Chấm bằng máy, so từng từ · không tính hoa/thường, dấu câu, chính tả Anh – Mỹ, số viết bằng chữ hay số</span>
        {onNext && <button className="wr-btn wr-btn--ghost" onClick={onNext}>Câu tiếp theo {IcArrow(14)}</button>}
      </div>
    </div>
  )
}
