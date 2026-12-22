import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as rs from '../store/readingStore.js'
import { BandChip } from '../components/IeltsGrade.jsx'
import VocabSelectPopover from '../components/vocab/VocabSelectPopover.jsx'
import { blockReload } from '../realtime/reloadGuard.js'
import '../components/writing/writing.css'
import '../components/reading/reading.css'

// Luyện Reading IELTS — thử nghiệm riêng tư (cùng tài khoản với Writing/Từ vựng).
// AI ra 1 bài đọc học thuật + câu hỏi dạng thật; chấm bằng code ở server; sau khi nộp
// mới thấy đáp án, giải thích và câu trong bài chứa đáp án. Bôi đen từ để lưu vào kho từ.

const TYPES = [
  ['headings', 'Matching headings'],
  ['tfng', 'True / False / Not Given'],
  ['mcq', 'Trắc nghiệm A–D'],
  ['completion', 'Điền từ (Sentence completion)'],
]
const TYPE_LABEL = Object.fromEntries(TYPES)
// Độ khó — khớp reading_practice.LEVELS ở server
const LEVELS = [
  ['medium', 'Vừa', 'Band 6–6.5 · như Passage 1'],
  ['hard', 'Khó', 'Band 7–7.5 · như Passage 2'],
  ['expert', 'Rất khó', 'Band 8+ · như Passage 3'],
]
const LEVEL_LABEL = Object.fromEntries(LEVELS.map(([id, label]) => [id, label]))
const ROMAN = ['i', 'ii', 'iii', 'iv', 'v', 'vi', 'vii', 'viii', 'ix', 'x', 'xi', 'xii']

const fmtDt = iso => iso ? new Date(iso).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''
const fmtTime = s => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
const Spinner = () => <span className="wr-spinner" aria-hidden="true" />
const Back = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M19 12H5" /><path d="m12 19-7-7 7-7" /></svg>
)

export default function ReadingPracticePage({ onBack }) {
  const [list, setList] = useState(null)
  const [openId, setOpenId] = useState(null)
  const [topic, setTopic] = useState('')
  const [types, setTypes] = useState(TYPES.map(t => t[0]))
  const [level, setLevel] = useState(() => localStorage.getItem('reading_level') || 'hard')
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState('')

  const reload = useCallback(() => {
    rs.listPassages().then(setList).catch(e => { setList([]); setError(e.message) })
  }, [])
  useEffect(() => { reload() }, [reload])
  useEffect(() => (creating ? blockReload('reading-generate') : undefined), [creating])

  const create = async () => {
    setCreating(true); setError('')
    try {
      const p = await rs.createPassage(topic.trim(), types, level)
      setTopic('')
      setOpenId(p.id)
      reload()
    } catch (e) {
      setError(e.message)
    } finally {
      setCreating(false)
    }
  }

  const remove = async (id) => {
    if (!window.confirm('Xoá bài đọc này cùng các lần làm?')) return
    try { await rs.deletePassage(id); reload() } catch (e) { setError(e.message) }
  }

  if (openId) return <PassageView id={openId} onClose={() => { setOpenId(null); reload() }} />

  return (
    <div className="wr-page">
      <div className="wr-container">
        <button className="wr-back" onClick={onBack}><Back /> Trang chủ</button>
        <header className="wr-hero">
          <span className="wr-eyebrow">IELTS Academic Reading</span>
          <h1>Luyện Reading</h1>
          <p>AI viết một bài đọc học thuật như đề thật kèm 12–16 câu hỏi. Làm trong 20 phút, nộp bài để xem đáp án,
            giải thích và câu trong bài chứa đáp án. Gặp từ mới thì bôi đen để tra nghĩa và lưu vào kho từ vựng.</p>
        </header>

        <div className="rd-create">
          <div className="wr-topic">
            <label htmlFor="rd-topic">Chủ đề bài đọc <span>(không bắt buộc)</span></label>
            <input id="rd-topic" value={topic} maxLength={120} disabled={creating}
              placeholder="vd: history of chocolate, coral reefs, urban farming… — để trống để AI chọn"
              onChange={e => setTopic(e.target.value)} />
          </div>
          <div className="rd-types">
            <span>Độ khó</span>
            {LEVELS.map(([id, label, desc]) => (
              <label key={id} className={`rd-type ${level === id ? 'on' : ''}`} title={desc}>
                <input type="radio" name="rd-level" checked={level === id} disabled={creating}
                  onChange={() => { setLevel(id); localStorage.setItem('reading_level', id) }} />
                {label} <small className="rd-level-desc">{desc}</small>
              </label>
            ))}
          </div>
          <div className="rd-types">
            <span>Dạng câu hỏi</span>
            {TYPES.map(([id, label]) => (
              <label key={id} className={`rd-type ${types.includes(id) ? 'on' : ''}`}>
                <input type="checkbox" checked={types.includes(id)} disabled={creating}
                  onChange={() => setTypes(t => t.includes(id) ? (t.length > 1 ? t.filter(x => x !== id) : t) : [...t, id])} />
                {label}
              </label>
            ))}
          </div>
          <button className="wr-btn wr-btn--primary" disabled={creating} onClick={create}>
            {creating ? <><Spinner /> AI đang viết bài đọc và câu hỏi (~40 giây)…</> : 'Tạo bài đọc mới'}
          </button>
        </div>

        {error && <div className="wr-error">{error}</div>}

        <section className="wr-history">
          <h3>Bài đã làm</h3>
          {list == null ? <div className="wr-muted"><Spinner /> Đang tải…</div>
            : list.length === 0 ? <div className="wr-muted">Chưa có bài nào — tạo bài đầu tiên ở trên.</div>
              : (
                <ul>
                  {list.map(p => (
                    <li key={p.id} className="wr-history-item">
                      <button className="wr-history-main" onClick={() => setOpenId(p.id)}>
                        <span className="wr-tag wr-tag--task1">Reading</span>
                        <span className="wr-history-text">
                          <strong style={{ textTransform: 'none' }}>{p.title}</strong>
                          <span>{p.topic} · {p.total} câu{p.level ? ` · ${LEVEL_LABEL[p.level] || p.level}` : ''}</span>
                        </span>
                        <span className="wr-history-meta">
                          {p.lastScore != null ? <><span>{p.lastScore}/{p.total}</span><BandChip band={p.lastBand} size="sm" /></> : <span>Chưa làm</span>}
                          <span className="wr-muted-sm">{fmtDt(p.createdAt)}</span>
                        </span>
                      </button>
                      <button className="wr-icon-btn" title="Xoá" onClick={() => remove(p.id)}>
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><path d="M3 6h18" /><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" /><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" /></svg>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
        </section>
      </div>
      <VocabSelectPopover source="reading" />
    </div>
  )
}

/* ═══════════════════ Làm 1 bài đọc ═══════════════════ */

function PassageView({ id, onClose }) {
  const [p, setP] = useState(null)
  const [error, setError] = useState('')
  const [answers, setAnswers] = useState({})
  const [mode, setMode] = useState('doing')      // doing | review
  const [shownAttempt, setShownAttempt] = useState(null)
  const [seconds, setSeconds] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [highlight, setHighlight] = useState(null)   // { label, text }
  const passageRef = useRef(null)

  useEffect(() => {
    rs.getPassage(id).then(d => {
      setP(d)
      if (d.attempts.length) { setMode('review'); setShownAttempt(d.attempts.at(-1)) }
    }).catch(e => setError(e.message))
  }, [id])

  useEffect(() => {
    if (mode !== 'doing' || !p) return
    const t = setInterval(() => setSeconds(s => s + 1), 1000)
    return () => clearInterval(t)
  }, [mode, p])

  const dirty = mode === 'doing' && Object.values(answers).some(v => v)
  useEffect(() => (dirty || submitting ? blockReload('reading-doing') : undefined), [dirty, submitting])

  const resultByN = useMemo(() => {
    const m = {}
    for (const it of shownAttempt?.result?.items || []) m[it.n] = it
    return m
  }, [shownAttempt])

  if (error) return (
    <div className="wr-page"><div className="wr-container">
      <button className="wr-back" onClick={onClose}><Back /> Danh sách bài</button>
      <div className="wr-error">{error}</div>
    </div></div>
  )
  if (!p) return <div className="wr-page"><div className="wr-container wr-muted"><Spinner /> Đang tải bài đọc…</div></div>

  const d = p.data
  const total = d.groups.reduce((a, g) => a + g.questions.length, 0)
  const answered = Object.values(answers).filter(Boolean).length
  const limit = (d.timeLimit || 20) * 60
  const review = mode === 'review'
  const set = (n, v) => setAnswers(a => ({ ...a, [n]: v }))

  const submit = async () => {
    if (answered < total && !window.confirm(`Bạn mới làm ${answered}/${total} câu. Nộp bài luôn?`)) return
    setSubmitting(true)
    try {
      const np = await rs.submitPassage(p.id, answers, seconds)
      setP(np)
      setShownAttempt(np.attempts.at(-1))
      setMode('review')
      window.scrollTo({ top: 0, behavior: 'smooth' })
    } catch (e) {
      setError(e.message)
    } finally {
      setSubmitting(false)
    }
  }

  const redo = () => { setAnswers({}); setSeconds(0); setHighlight(null); setMode('doing') }

  const showEvidence = (q) => {
    const para = d.paragraphs.find(x => x.text.toLowerCase().includes((q.evidence || '').toLowerCase().slice(0, 40)))
    setHighlight({ label: para?.label, text: q.evidence })
    setTimeout(() => passageRef.current?.querySelector('mark.rd-evidence')?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50)
  }

  const valueOf = n => (review ? shownAttempt?.answers?.[String(n)] : answers[n]) || ''
  const res = shownAttempt?.result

  return (
    <div className="wr-page rd-page">
      <div className="wr-container wr-container--wide">
        <div className="rd-topbar">
          <button className="wr-back" onClick={onClose}><Back /> Danh sách bài</button>
          {!review ? (
            <div className="rd-status">
              <span className={`rd-timer ${seconds > limit ? 'over' : ''}`}>{fmtTime(seconds)} / {fmtTime(limit)}</span>
              <span className="wr-muted-sm">{answered}/{total} câu</span>
              <button className="wr-btn wr-btn--primary" disabled={submitting} onClick={submit}>
                {submitting ? <><Spinner /> Đang chấm…</> : 'Nộp bài'}
              </button>
            </div>
          ) : (
            <div className="rd-status">
              <button className="wr-btn wr-btn--ghost" onClick={redo}>Làm lại</button>
            </div>
          )}
        </div>

        {review && res && (
          <div className="rd-summary">
            <BandChip band={res.band} size="lg" />
            <div className="rd-summary-main">
              <div className="rd-score">{res.score}/{res.total} câu đúng</div>
              <div className="wr-muted-sm">
                Band ước tính (quy đổi theo thang 40 câu) · {shownAttempt.seconds != null && `làm trong ${fmtTime(shownAttempt.seconds)} · `}{fmtDt(shownAttempt.createdAt)}
              </div>
            </div>
            <div className="rd-bytype">
              {Object.entries(res.byType).map(([t, s]) => (
                <span key={t} className={s.correct === s.total ? 'ok' : ''}>{TYPE_LABEL[t]}: <b>{s.correct}/{s.total}</b></span>
              ))}
            </div>
            {p.attempts.length > 1 && (
              <div className="rd-attempts">
                {p.attempts.map((a, i) => (
                  <button key={a.id} className={`wr-essay-pill ${a.id === shownAttempt.id ? 'active' : ''}`} onClick={() => setShownAttempt(a)}>
                    Lần {i + 1}: {a.result.score}/{a.result.total}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="rd-split">
          <article className="rd-passage" ref={passageRef} data-vocab-select>
            <h2>{d.title}</h2>
            <p className="wr-muted-sm rd-hint">Mẹo: bôi đen một từ hoặc cụm từ để tra nghĩa và lưu vào kho từ vựng.</p>
            {d.paragraphs.map(par => (
              <p key={par.label} className={`rd-para ${highlight?.label === par.label ? 'focus' : ''}`}>
                <span className="rd-label">{par.label}</span>
                <Highlighted text={par.text} mark={highlight?.label === par.label ? highlight.text : null} />
              </p>
            ))}
          </article>

          <section className="rd-questions" data-vocab-select>
            {d.groups.map((g, gi) => {
              const first = g.questions[0].n, last = g.questions.at(-1).n
              return (
                <div key={gi} className="rd-group">
                  <h3>Questions {first}{last !== first ? `–${last}` : ''} <span>{TYPE_LABEL[g.type]}</span></h3>
                  <p className="rd-instr">{g.instructions}</p>
                  {g.type === 'headings' && (
                    <ol className="rd-headings">
                      {g.headings.map((h, i) => <li key={i}><b>{ROMAN[i]}</b> {h}</li>)}
                    </ol>
                  )}
                  {g.questions.map(q => (
                    <Question key={q.n} g={g} q={q} value={valueOf(q.n)} onChange={v => set(q.n, v)}
                      review={review} result={resultByN[q.n]} onEvidence={() => showEvidence(q)} />
                  ))}
                </div>
              )
            })}
            {!review && (
              <button className="wr-btn wr-btn--primary rd-submit-bottom" disabled={submitting} onClick={submit}>
                {submitting ? <><Spinner /> Đang chấm…</> : `Nộp bài (${answered}/${total})`}
              </button>
            )}
          </section>
        </div>
      </div>
      <VocabSelectPopover source="reading" />
    </div>
  )
}

function Highlighted({ text, mark }) {
  if (!mark) return text
  const i = text.toLowerCase().indexOf(mark.toLowerCase())
  if (i < 0) return text
  return <>{text.slice(0, i)}<mark className="rd-evidence">{text.slice(i, i + mark.length)}</mark>{text.slice(i + mark.length)}</>
}

function Question({ g, q, value, onChange, review, result, onEvidence }) {
  const ok = result?.correct
  const cls = review ? (ok ? 'ok' : 'bad') : ''
  const answerLabel = g.type === 'mcq' ? `${q.answer}. ${q.options['ABCD'.indexOf(q.answer)]}` : q.answer

  let body
  if (g.type === 'tfng') {
    body = (
      <>
        <p className="rd-q-text">{q.statement}</p>
        <div className="rd-choices">
          {['TRUE', 'FALSE', 'NOT GIVEN'].map(c => (
            <button key={c} disabled={review}
              className={`rd-choice ${value === c ? 'sel' : ''} ${review && q.answer === c ? 'right' : ''}`}
              onClick={() => onChange(value === c ? '' : c)}>{c}</button>
          ))}
        </div>
      </>
    )
  } else if (g.type === 'mcq') {
    body = (
      <>
        <p className="rd-q-text">{q.question}</p>
        <div className="rd-options">
          {q.options.map((o, i) => {
            const L = 'ABCD'[i]
            return (
              <label key={L} className={`rd-option ${value === L ? 'sel' : ''} ${review && q.answer === L ? 'right' : ''}`}>
                <input type="radio" name={`q${q.n}`} checked={value === L} disabled={review} onChange={() => onChange(L)} />
                <b>{L}</b> {o}
              </label>
            )
          })}
        </div>
      </>
    )
  } else if (g.type === 'headings') {
    body = (
      <div className="rd-q-inline">
        <span className="rd-q-text">Paragraph <b>{q.paragraph}</b></span>
        <select value={value} disabled={review} onChange={e => onChange(e.target.value)}>
          <option value="">— chọn heading —</option>
          {g.headings.map((_, i) => <option key={i} value={ROMAN[i]}>{ROMAN[i]}</option>)}
        </select>
      </div>
    )
  } else {
    const [a, b] = q.sentence.split('______')
    body = (
      <p className="rd-q-text">
        {a}
        <input className="rd-blank" value={value} disabled={review} spellCheck={false}
          onChange={e => onChange(e.target.value)} placeholder="…" />
        {b}
      </p>
    )
  }

  return (
    <div className={`rd-q ${cls}`}>
      <span className="rd-q-n">{q.n}</span>
      <div className="rd-q-body">
        {body}
        {review && result && (
          <div className="rd-feedback">
            <div className="rd-fb-line">
              {ok ? <span className="rd-fb-ok">✓ Đúng</span> : <span className="rd-fb-bad">✗ {value ? `Bạn chọn: ${value}` : 'Bỏ trống'}</span>}
              {!ok && <span>Đáp án: <b>{answerLabel}</b></span>}
              {q.evidence && <button className="wr-link-btn" onClick={onEvidence}>Xem trong bài</button>}
            </div>
            {q.explain && <div className="rd-fb-explain">{q.explain}</div>}
          </div>
        )}
      </div>
    </div>
  )
}
