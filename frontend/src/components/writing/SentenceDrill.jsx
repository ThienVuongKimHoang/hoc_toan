import { useEffect, useMemo, useState } from 'react'
import * as ws from '../../store/writingStore.js'
import * as vocabStore from '../../store/vocabStore.js'
import { AnnotatedEssay, BandChip, ANNOT_TYPES } from '../IeltsGrade.jsx'
import { blockReload } from '../../realtime/reloadGuard.js'

// Luyện viết câu: mỗi bài là 1 câu độc lập — paraphrase, viết theo ngữ cảnh, nâng cấp câu,
// nối câu, dịch Việt → Anh. AI ra bộ ~8 câu, chấm từng câu và đưa cách viết hay hơn.

export const SENTENCE_TYPES = {
  paraphrase: { label: 'Paraphrase', desc: 'Viết lại cùng nghĩa, đổi cả từ lẫn cấu trúc' },
  context: { label: 'Viết theo ngữ cảnh', desc: 'Đọc đoạn văn, viết câu tiếp theo đúng ý được giao' },
  upgrade: { label: 'Nâng cấp câu', desc: 'Biến câu band 5 thành câu band 7+' },
  combine: { label: 'Nối câu', desc: 'Gộp vài câu ngắn thành 1 câu phức' },
  translate: { label: 'Dịch Việt → Anh', desc: 'Diễn đạt tự nhiên, không dịch từng chữ' },
}
const CHECKS = [
  ['meaning', 'Giữ đúng nghĩa', 2],
  ['taskFit', 'Đúng yêu cầu', 2],
  ['range', 'Độ đa dạng', 4],
]

const Svg = ({ size = 16, children }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>
)
const Ic = {
  pen: s => <Svg size={s}><path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" /></Svg>,
  spark: s => <Svg size={s}><path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M5.6 18.4l2.8-2.8M15.6 8.4l2.8-2.8" /></Svg>,
  back: s => <Svg size={s}><path d="M19 12H5M12 19l-7-7 7-7" /></Svg>,
  arrow: s => <Svg size={s}><path d="M5 12h14M12 5l7 7-7 7" /></Svg>,
  check: s => <Svg size={s}><path d="M20 6 9 17l-5-5" /></Svg>,
  bulb: s => <Svg size={s}><path d="M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7V17h8v-2.3A7 7 0 0 0 12 2Z" /></Svg>,
  trash: s => <Svg size={s}><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6" /></Svg>,
  copy: s => <Svg size={s}><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></Svg>,
}
const Spinner = () => <span className="wr-spinner" aria-hidden="true" />
const fmtDt = iso => iso ? new Date(iso).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''

// Từ đang ôn để lồng vào bài: ưu tiên từ đến hạn, rồi từ khoảng ôn ngắn (dễ quên)
async function pickQueueWords(n = 4) {
  const [{ vocabulary }, progress, mine] = await Promise.all([
    import('../../data/vocabulary.js'), vocabStore.getVocabProgress(), vocabStore.listMine().catch(() => []),
  ])
  const byId = new Map([...vocabulary, ...mine].map(w => [w.id, w]))
  const now = Date.now()
  const q = (progress || []).filter(p => p.inQueue && byId.has(p.wordId))
    .map(p => ({ p, w: byId.get(p.wordId), r: Math.random() }))
  q.sort((a, b) => {
    const da = a.p.dueAt && Date.parse(a.p.dueAt) <= now ? 0 : 1, db = b.p.dueAt && Date.parse(b.p.dueAt) <= now ? 0 : 1
    return da - db || (a.p.intervalDays || 0) - (b.p.intervalDays || 0) || a.r - b.r
  })
  // trộn nhẹ trong nhóm đầu để mỗi bộ ra từ khác nhau
  const head = q.slice(0, n * 3).sort((a, b) => a.r - b.r).slice(0, n)
  return head.map(({ w }) => ({ id: w.id, word: w.word, vietnamese: w.vietnamese }))
}

/* ─── Thẻ tạo bộ câu ở trang Writing ─── */
export function SentenceDrillCard({ topicHint, disabled, onBusy, onCreated, onError }) {
  const [types, setTypes] = useState([])          // [] = trộn đủ 5 dạng
  const [useVocab, setUseVocab] = useState(true)
  const [busy, setBusy] = useState(false)
  const toggle = t => setTypes(ts => ts.includes(t) ? ts.filter(x => x !== t) : [...ts, t])

  const create = async () => {
    setBusy(true); onBusy?.(true); onError?.('')
    try {
      const words = useVocab ? await pickQueueWords().catch(() => []) : []
      const s = await ws.createSentenceSet(types, topicHint, words)
      onCreated(s)
    } catch (e) {
      onError?.(e.message)
    } finally {
      setBusy(false); onBusy?.(false)
    }
  }

  return (
    <div className="wr-task-card wr-task-card--sentence">
      <div className="wr-task-icon">{Ic.pen(26)}</div>
      <div className="wr-task-part">Luyện câu</div>
      <h2>Luyện viết câu</h2>
      <p>Viết câu cho hay hơn: paraphrase, viết theo ngữ cảnh, nâng cấp, nối câu, dịch Việt → Anh · 8 câu mỗi bộ</p>
      <div className="wr-sd-types">
        {Object.entries(SENTENCE_TYPES).map(([k, t]) => (
          <button key={k} type="button" title={t.desc} disabled={busy || disabled}
            className={`wr-sd-type${types.includes(k) ? ' on' : ''}`} onClick={() => toggle(k)}>{t.label}</button>
        ))}
      </div>
      <span className="wr-muted-sm">{types.length ? `Chỉ luyện: ${types.map(t => SENTENCE_TYPES[t].label).join(', ')}` : 'Không chọn = trộn cả 5 dạng'}</span>
      <label className="wr-sd-check">
        <input type="checkbox" checked={useVocab} disabled={busy || disabled} onChange={e => setUseVocab(e.target.checked)} />
        Lồng từ đang ôn vào bài (bắt buộc dùng)
      </label>
      <button className="wr-btn wr-btn--primary" disabled={busy || disabled} onClick={create}>
        {busy ? <><Spinner /> Đang ra bài… (~30 giây)</> : <>{Ic.spark(16)} Tạo bộ câu mới</>}
      </button>
    </div>
  )
}

/* ─── Danh sách bộ câu đã luyện ─── */
export function SentenceSetList({ list, onOpen, onDelete }) {
  if (!list?.length) return null
  return (
    <section className="wr-history">
      <h3>Bộ câu đã luyện</h3>
      <ul>
        {list.map(s => (
          <li key={s.id} className="wr-history-item">
            <button className="wr-history-main" onClick={() => onOpen(s.id)}>
              <span className="wr-tag wr-tag--sentence">Luyện câu</span>
              <span className="wr-history-text">
                <strong style={{ textTransform: 'none' }}>{s.topic || `Bộ ${s.itemCount} câu luyện viết`}</strong>
                <span>{(s.types || []).map(t => SENTENCE_TYPES[t]?.label || t).join(' · ')}</span>
              </span>
              <span className="wr-history-meta">
                <span>{s.done}/{s.itemCount} câu</span>
                {s.avgBand != null && <BandChip band={s.avgBand} size="sm" />}
                <span>{fmtDt(s.createdAt)}</span>
              </span>
            </button>
            <button className="wr-icon-btn" title="Xoá bộ câu" onClick={() => onDelete(s.id)}>{Ic.trash(16)}</button>
          </li>
        ))}
      </ul>
    </section>
  )
}

/* ─── Làm 1 bộ câu ─── */
export function SentenceSetView({ id, onClose }) {
  const [set, setSet] = useState(null)
  const [error, setError] = useState('')
  const [active, setActive] = useState(null)
  const [drafts, setDrafts] = useState({})
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    ws.getSentenceSet(id).then(s => {
      setSet(s)
      const done = new Set(s.attempts.map(a => a.itemId))
      setActive((s.data.items.find(i => !done.has(i.id)) || s.data.items[0])?.id)
    }).catch(e => setError(e.message))
  }, [id])

  const dirty = busy || Object.values(drafts).some(v => v.trim())
  useEffect(() => (dirty ? blockReload('sentence-practice') : undefined), [dirty])

  const byItem = useMemo(() => {
    const m = {}
    for (const a of set?.attempts || []) (m[a.itemId] ||= []).push(a)
    return m
  }, [set])

  if (error) return (
    <div className="wr-page"><div className="wr-container">
      <button className="wr-back" onClick={onClose}>{Ic.back(16)} Quay lại</button>
      <div className="wr-error">{error}</div>
    </div></div>
  )
  if (!set) return <div className="wr-page"><div className="wr-container wr-muted"><Spinner /> Đang tải…</div></div>

  const items = set.data.items
  const idx = Math.max(0, items.findIndex(i => i.id === active))
  const item = items[idx]
  const next = items[idx + 1]

  return (
    <div className="wr-page">
      <div className="wr-container wr-container--wide" data-vocab-select>
        <button className="wr-back" onClick={onClose}>{Ic.back(16)} Danh sách bài</button>
        <div className="wr-prompt-head">
          <span className="wr-tag wr-tag--sentence">Luyện viết câu</span>
          {set.data.topic && <span className="wr-muted-sm">Chủ đề: {set.data.topic}</span>}
          <span className="wr-muted-sm">{Object.keys(byItem).length}/{items.length} câu đã làm</span>
        </div>

        <div className="wr-sentence">
          <ol className="wr-steps">
            {items.map((it, i) => {
              const last = byItem[it.id]?.at(-1)
              return (
                <li key={it.id}>
                  <button className={`wr-step ${it.id === item.id ? 'active' : ''} ${last ? 'done' : ''}`} onClick={() => setActive(it.id)}>
                    <span className="wr-step-num">{last ? Ic.check(13) : i + 1}</span>
                    <span className="wr-step-label">{SENTENCE_TYPES[it.type]?.label}<small>{it.focusLabel}</small></span>
                    {last && <BandChip band={last.result.band} size="sm" />}
                  </button>
                </li>
              )
            })}
          </ol>

          <ItemPanel key={item.id} item={item} n={idx + 1} total={items.length} history={byItem[item.id] || []}
            draft={drafts[item.id] ?? ''} setDraft={v => setDrafts(d => ({ ...d, [item.id]: v }))}
            busy={busy} setBusy={setBusy} setId={set.id}
            onAttempt={a => setSet(s => ({ ...s, attempts: [...s.attempts, a] }))}
            onNext={next ? () => setActive(next.id) : onClose} nextLabel={next ? 'Câu tiếp theo' : 'Xong bộ này'} />
        </div>
      </div>
    </div>
  )
}

function Source({ item }) {
  if (item.type === 'combine') {
    return (
      <ol className="wr-sd-parts">{item.parts.map((p, i) => <li key={i}>{p}</li>)}</ol>
    )
  }
  if (item.type === 'context') {
    return (
      <div className="wr-sd-context">
        <p>{item.context} <span className="wr-sd-blank">[câu của bạn]</span></p>
        <div className="wr-sd-idea"><b>Ý cần viết:</b> {item.idea}</div>
      </div>
    )
  }
  return <p className={`wr-sd-source${item.type === 'translate' ? ' wr-sd-source--vi' : ''}`}>{item.source}</p>
}

function ItemPanel({ item, n, total, history, draft, setDraft, busy, setBusy, setId, onAttempt, onNext, nextLabel }) {
  const [error, setError] = useState('')
  const [showHint, setShowHint] = useState(false)
  const [showRefs, setShowRefs] = useState(false)
  const latest = history.at(-1)

  const submit = async () => {
    if (!draft.trim() || busy) return
    setBusy(true); setError('')
    try {
      onAttempt(await ws.gradeSentenceItem(setId, item.id, draft.trim()))
      setDraft('')
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="wr-step-panel">
      <div className="wr-step-head">
        <span className="wr-step-count">Câu {n}/{total}</span>
        <h3>{SENTENCE_TYPES[item.type]?.label}</h3>
        <div className="wr-sd-tags">
          <span className="wr-tag wr-tag--soft">Cấu trúc gợi ý: {item.focusLabel}</span>
          {item.word && <span className="wr-tag wr-tag--word">Từ bắt buộc: {item.word}{item.wordVi && ` — ${item.wordVi}`}</span>}
        </div>
        <p>{item.instruction}</p>
        <Source item={item} />
        {item.hint && (showHint
          ? <div className="wr-hint">{Ic.bulb(15)} <span>{item.hint}</span></div>
          : <button className="wr-link-btn" onClick={() => setShowHint(true)}>{Ic.bulb(13)} Xem gợi ý</button>)}
      </div>

      <div className="wr-compose">
        <textarea value={draft} rows={3} disabled={busy}
          placeholder={latest ? 'Viết lại theo nhận xét để luyện tiếp…' : 'Viết câu tiếng Anh của bạn ở đây…'}
          onChange={e => setDraft(e.target.value)}
          onKeyDown={e => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') submit() }} />
        <div className="wr-compose-bar">
          <span className="wr-muted-sm">Ctrl/⌘ + Enter để chấm</span>
          <button className="wr-btn wr-btn--primary" disabled={busy || !draft.trim()} onClick={submit}>
            {busy ? <><Spinner /> AI đang chấm…</> : 'Chấm câu này'}
          </button>
        </div>
        {error && <div className="wr-error">{error}</div>}
      </div>

      {latest && <ItemResult attempt={latest} item={item} onUse={setDraft} onNext={onNext} nextLabel={nextLabel} />}

      {item.references?.length > 0 && (
        <div className="wr-result-block wr-sd-refs">
          {latest || showRefs ? (
            <>
              <h4>Câu mẫu band 7.5 – 8 <span className="wr-muted-sm">— mỗi câu một cách viết</span></h4>
              <ul className="wr-sd-better">
                {item.references.map((r, i) => <li key={i}><p>{r.text}</p>{r.note && <span>{r.note}</span>}</li>)}
              </ul>
            </>
          ) : (
            <button className="wr-link-btn" onClick={() => setShowRefs(true)}>Xem câu mẫu (nên tự viết trước)</button>
          )}
        </div>
      )}

      {history.length > 1 && (
        <details className="wr-past">
          <summary>Các lần viết trước ({history.length - 1})</summary>
          <ul>
            {history.slice(0, -1).reverse().map(a => (
              <li key={a.id}><BandChip band={a.result.band} size="sm" /> <span>{a.text}</span> <span className="wr-muted-sm">{fmtDt(a.createdAt)}</span></li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}

function ItemResult({ attempt, item, onUse, onNext, nextLabel }) {
  const r = attempt.result
  const errors = r.errors || []
  const ov = r.overlap
  return (
    <div className="wr-result">
      <div className="wr-result-head">
        <BandChip band={r.band} />
        <div>
          <div className="wr-result-title">Band ước tính cho câu này</div>
          <div className="wr-result-verdict">{r.verdict}</div>
        </div>
      </div>
      {r.repeated && <div className="wr-note">Câu này giống hệt lần nộp trước nên giữ nguyên kết quả chấm cũ.</div>}

      <div className="wr-checks">
        {CHECKS.map(([k, label, max]) => (
          <div key={k} className="wr-check">
            <span className="wr-check-label">{label}</span>
            <span className="wr-check-dots">{Array.from({ length: max }, (_, i) => <i key={i} className={i < (r.checks?.[k] ?? 0) ? 'on' : ''} />)}</span>
            <span className="wr-check-val">{r.checks?.[k] ?? 0}/{max}</span>
          </div>
        ))}
        <div className="wr-check-formula">
          Band = 3 + ½ × (Giữ nghĩa + Đúng yêu cầu) + Độ đa dạng{errors.length > 0 ? ' − lỗi (0.5 lỗi nhỏ, 1 lỗi nặng, trừ tối đa 1.5)' : ''}
        </div>
      </div>

      {ov && (
        <div className={`wr-sd-overlap${item.type === 'paraphrase' && (ov.copiedPct >= 75 || ov.longestRun >= 6) ? ' bad' : ''}`}>
          <div className="wr-sd-overlap-bar"><i style={{ width: `${Math.min(100, ov.copiedPct)}%` }} /></div>
          <span>Giữ lại <b>{ov.copiedPct}%</b> từ của câu gốc{ov.longestText && <> · cụm chép nguyên văn dài nhất: <q>{ov.longestText}</q> ({ov.longestRun} từ)</>}
            {item.type === 'paraphrase' && (ov.copiedPct >= 75 || ov.longestRun >= 6) && ' — quá sát câu gốc, hãy đổi cấu trúc nhiều hơn'}</span>
        </div>
      )}
      {r.wordUsed != null && (
        <div className={`wr-sd-word ${r.wordUsed ? 'ok' : 'bad'}`}>
          {r.wordUsed ? <>{Ic.check(14)} Đã dùng từ <b>{item.word}</b>{r.vocabProgress && ' · tính là 1 lần ôn từ này'}</> : <>Chưa dùng từ bắt buộc <b>{item.word}</b></>}
        </div>
      )}

      <div className="wr-result-block">
        <h4>Câu của bạn {errors.length > 0 && <span className="wr-muted-sm">— bấm vào chỗ tô màu để xem lỗi</span>}</h4>
        <AnnotatedEssay text={attempt.text} corrections={errors} editable={false} canEdit={false} />
      </div>

      {errors.length > 0 ? (
        <div className="wr-result-block">
          <h4>Lỗi cần sửa ({errors.length})</h4>
          <ul className="wr-errors">
            {errors.map((e, i) => (
              <li key={i} className={`wr-err wr-err--${e.type}`}>
                <span className="wr-err-type">{ANNOT_TYPES[e.type] || e.type}{e.severity === 'major' && <em>nặng</em>}</span>
                <span className="wr-err-change"><s>{e.error}</s> {Ic.arrow(12)} <b>{e.fix}</b></span>
                <span className="wr-err-explain">{e.explain}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : <div className="wr-ok">{Ic.check(15)} Không phát hiện lỗi ngữ pháp hay từ vựng.</div>}

      {r.good?.length > 0 && (
        <div className="wr-result-block">
          <h4>Điểm tốt</h4>
          <ul className="wr-tips wr-sd-good">{r.good.map((g, i) => <li key={i}>{g}</li>)}</ul>
        </div>
      )}
      {r.suggestions?.length > 0 && (
        <div className="wr-result-block">
          <h4>Gợi ý diễn đạt <span className="wr-muted-sm">— không phải lỗi, không trừ điểm</span></h4>
          <ul className="wr-suggests">
            {r.suggestions.map((x, i) => (
              <li key={i}>
                <span className="wr-err-change">{x.original && <><span className="wr-sug-old">{x.original}</span> {Ic.arrow(12)} </>}<b>{x.better}</b></span>
                {x.explain && <span className="wr-err-explain">{x.explain}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {r.corrected && r.corrected.trim() !== attempt.text.trim() && (
        <div className="wr-result-block wr-sample">
          <h4>Câu đã sửa lỗi</h4>
          <p>{r.corrected}</p>
          <button className="wr-link-btn" onClick={() => onUse(r.corrected)}>{Ic.copy(13)} Chép vào ô viết để chỉnh tiếp</button>
        </div>
      )}
      {r.better?.length > 0 && (
        <div className="wr-result-block wr-sample wr-sample--gold">
          <h4>Nâng câu của bạn lên band 7.5 – 8</h4>
          <ul className="wr-sd-better">
            {r.better.map((b, i) => <li key={i}><p>{b.text}</p>{b.note && <span>{b.note}</span>}</li>)}
          </ul>
        </div>
      )}
      {r.tips?.length > 0 && (
        <div className="wr-result-block">
          <h4>Mẹo cải thiện</h4>
          <ul className="wr-tips">{r.tips.map((t, i) => <li key={i}>{t}</li>)}</ul>
        </div>
      )}
      <div className="wr-result-foot">
        <span className="wr-muted-sm">Chấm bởi {r.model} · {fmtDt(attempt.createdAt)}</span>
        <button className="wr-btn wr-btn--ghost" onClick={onNext}>{nextLabel} {Ic.arrow(14)}</button>
      </div>
    </div>
  )
}
