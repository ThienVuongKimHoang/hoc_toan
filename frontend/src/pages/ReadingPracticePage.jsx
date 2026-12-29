import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as rs from '../store/readingStore.js'
import { BandChip } from '../components/IeltsGrade.jsx'
import VocabSelectPopover from '../components/vocab/VocabSelectPopover.jsx'
import LabelDiagram from '../components/LabelDiagram.jsx'
import { blockReload } from '../realtime/reloadGuard.js'
import '../components/writing/writing.css'
import '../components/reading/reading.css'

// Luyện Reading IELTS — thử nghiệm riêng tư (cùng tài khoản với Writing/Từ vựng).
// AI ra bài đọc học thuật + câu hỏi theo đủ 14 dạng của đề thật (mỗi passage 2–3 dạng, 13–14 câu),
// hoặc đề đủ 3 passage / 40 câu / 60 phút. Chấm bằng code ở server; sau khi nộp mới thấy đáp án,
// giải thích và câu trong bài chứa đáp án. Bôi đen từ để lưu vào kho từ.

// Khớp reading_practice.QUESTION_TYPES ở server
const TYPES = [
  ['tfng', 'True / False / Not Given'],
  ['ynng', 'Yes / No / Not Given'],
  ['mcq', 'Trắc nghiệm A–D'],
  ['multi', 'Chọn 2 đáp án (Choose TWO)'],
  ['headings', 'Matching headings'],
  ['info', 'Matching information'],
  ['features', 'Matching features'],
  ['endings', 'Sentence endings'],
  ['summary_box', 'Summary (chọn từ hộp)'],
  ['summary', 'Summary completion'],
  ['completion', 'Sentence completion'],
  ['notes', 'Note completion'],
  ['table', 'Table completion'],
  ['flow', 'Flow-chart completion'],
  ['short', 'Short-answer'],
  ['diagram', 'Diagram labelling'],
]
const TYPE_LABEL = Object.fromEntries(TYPES)
// Độ khó — khớp reading_practice.LEVELS ở server
const LEVELS = [
  ['medium', 'Vừa', 'Band 6–6.5 · như Passage 1'],
  ['hard', 'Khó', 'Band 7–7.5 · như Passage 2'],
  ['expert', 'Rất khó', 'Band 8+ · như Passage 3'],
]
const LEVEL_LABEL = { ...Object.fromEntries(LEVELS.map(([id, label]) => [id, label])), test: 'Đề đủ 3 passage' }
const ROMAN = ['i', 'ii', 'iii', 'iv', 'v', 'vi', 'vii', 'viii', 'ix', 'x', 'xi', 'xii']
const LETTERS = 'ABCDEFGHIJKL'
const JOB_KEY = 'reading_job'
const MAX_TYPES = 5

const fmtDt = iso => iso ? new Date(iso).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''
const fmtTime = s => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
const Spinner = () => <span className="wr-spinner" aria-hidden="true" />
const Back = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M19 12H5" /><path d="m12 19-7-7 7-7" /></svg>
)
const passagesOf = d => d.passages || [d]
// số thứ tự câu của 1 mục (chọn 2 đáp án chiếm 2 số, vd. 14–15)
const numsOf = q => (q.n2 ? [q.n, q.n2] : [q.n])

export default function ReadingPracticePage({ onBack }) {
  const [list, setList] = useState(null)
  const [openId, setOpenId] = useState(null)
  const [mode, setMode] = useState(() => localStorage.getItem('reading_mode') || 'passage')
  const [topic, setTopic] = useState('')
  const [custom, setCustom] = useState(false)
  const [types, setTypes] = useState(['tfng', 'summary'])
  const [level, setLevel] = useState(() => localStorage.getItem('reading_level') || 'hard')
  const [job, setJob] = useState(null)          // { id, progress, message }
  const [error, setError] = useState('')

  const reload = useCallback(() => {
    rs.listPassages().then(setList).catch(e => { setList([]); setError(e.message) })
  }, [])
  useEffect(() => { reload() }, [reload])
  useEffect(() => (job ? blockReload('reading-generate') : undefined), [job])

  // Theo dõi tiến trình tạo bài; jobId lưu localStorage để F5 / mở lại trang vẫn theo tiếp
  useEffect(() => {
    const saved = localStorage.getItem(JOB_KEY)
    if (saved) setJob({ id: saved, progress: 0, message: 'Đang kiểm tra tiến trình…' })
  }, [])
  useEffect(() => {
    if (!job?.id) return
    let stop = false
    const tick = async () => {
      try {
        const s = await rs.getJob(job.id)
        if (stop) return
        if (s.status === 'done') {
          localStorage.removeItem(JOB_KEY); setJob(null); reload(); setOpenId(s.passageId)
        } else if (s.status === 'error') {
          localStorage.removeItem(JOB_KEY); setJob(null); setError(s.error)
        } else {
          setJob(j => j && { ...j, progress: s.progress, message: s.message })
          setTimeout(tick, 2000)
        }
      } catch (e) {
        if (stop) return
        localStorage.removeItem(JOB_KEY); setJob(null); setError(e.message)
      }
    }
    tick()
    return () => { stop = true }
  }, [job?.id, reload])

  const create = async () => {
    setError('')
    try {
      const { jobId } = await rs.createPassage({
        mode, topicHint: topic.trim(), level, types: mode === 'passage' && custom ? types : [],
      })
      localStorage.setItem(JOB_KEY, jobId)
      setJob({ id: jobId, progress: 0, message: 'Đang bắt đầu…' })
      setTopic('')
    } catch (e) {
      setError(e.message)
    }
  }

  const remove = async (id) => {
    if (!window.confirm('Xoá bài đọc này cùng các lần làm?')) return
    try { await rs.deletePassage(id); reload() } catch (e) { setError(e.message) }
  }

  const toggleType = id => setTypes(t => t.includes(id) ? (t.length > 1 ? t.filter(x => x !== id) : t)
    : t.length >= MAX_TYPES ? t : [...t, id])
  const busy = !!job

  if (openId) return <PassageView id={openId} onClose={() => { setOpenId(null); reload() }} />

  return (
    <div className="wr-page">
      <div className="wr-container">
        <button className="wr-back" onClick={onBack}><Back /> Trang chủ</button>
        <header className="wr-hero">
          <span className="wr-eyebrow">IELTS Academic Reading</span>
          <h1>Luyện Reading</h1>
          <p>AI viết bài đọc học thuật như đề thật, mỗi passage 13–14 câu gồm 2–3 dạng câu hỏi (đủ 14 dạng của đề thi),
            hoặc thi thử đủ 3 passage · 40 câu · 60 phút. Nộp bài để xem đáp án, giải thích và câu trong bài chứa đáp án.
            Gặp từ mới thì bôi đen để tra nghĩa và lưu vào kho từ vựng.</p>
        </header>

        <div className="rd-create">
          <div className="rd-types">
            <span>Chế độ</span>
            {[['passage', 'Một passage', '20 phút · 13–14 câu'], ['test', 'Đề đủ', '3 passage · 40 câu · 60 phút']].map(([id, label, desc]) => (
              <label key={id} className={`rd-type ${mode === id ? 'on' : ''}`}>
                <input type="radio" name="rd-mode" checked={mode === id} disabled={busy}
                  onChange={() => { setMode(id); localStorage.setItem('reading_mode', id) }} />
                {label} <small className="rd-level-desc">{desc}</small>
              </label>
            ))}
          </div>
          <div className="wr-topic">
            <label htmlFor="rd-topic">Chủ đề {mode === 'test' ? 'Passage 1' : 'bài đọc'} <span>(không bắt buộc)</span></label>
            <input id="rd-topic" value={topic} maxLength={120} disabled={busy}
              placeholder="vd: history of chocolate, coral reefs, urban farming… — để trống để AI chọn"
              onChange={e => setTopic(e.target.value)} />
          </div>
          {mode === 'passage' && <>
            <div className="rd-types">
              <span>Độ khó</span>
              {LEVELS.map(([id, label, desc]) => (
                <label key={id} className={`rd-type ${level === id ? 'on' : ''}`} title={desc}>
                  <input type="radio" name="rd-level" checked={level === id} disabled={busy}
                    onChange={() => { setLevel(id); localStorage.setItem('reading_level', id) }} />
                  {label} <small className="rd-level-desc">{desc}</small>
                </label>
              ))}
            </div>
            <div className="rd-types">
              <span>Dạng câu hỏi</span>
              <label className={`rd-type ${!custom ? 'on' : ''}`}>
                <input type="radio" name="rd-custom" checked={!custom} disabled={busy} onChange={() => setCustom(false)} />
                Như đề thật <small className="rd-level-desc">AI chọn 2–3 dạng hợp với độ khó</small>
              </label>
              <label className={`rd-type ${custom ? 'on' : ''}`}>
                <input type="radio" name="rd-custom" checked={custom} disabled={busy} onChange={() => setCustom(true)} />
                Tự chọn dạng
              </label>
            </div>
            {custom && (
              <div className="rd-types rd-types--pick">
                {TYPES.map(([id, label]) => (
                  <label key={id} className={`rd-type ${types.includes(id) ? 'on' : ''}`}>
                    <input type="checkbox" checked={types.includes(id)} disabled={busy} onChange={() => toggleType(id)} />
                    {label}
                  </label>
                ))}
                <small className="wr-muted-sm">Tối đa {MAX_TYPES} dạng trong một bài.</small>
              </div>
            )}
          </>}
          {job ? (
            <div className="rd-job">
              <div className="rd-job-head"><Spinner /> {job.message} <b>{job.progress}%</b></div>
              <div className="rd-bar"><span style={{ width: `${Math.max(3, job.progress)}%` }} /></div>
              <small className="wr-muted-sm">{mode === 'test' ? 'Đề đủ mất khoảng 2–3 phút.' : 'Mất khoảng 1 phút.'} Có thể rời trang, lát quay lại vẫn theo dõi tiếp.</small>
            </div>
          ) : (
            <button className="wr-btn wr-btn--primary" onClick={create}>
              {mode === 'test' ? 'Tạo đề đủ 3 passage' : 'Tạo bài đọc mới'}
            </button>
          )}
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
                        <span className={`wr-tag ${p.mode === 'test' ? 'wr-tag--task2' : 'wr-tag--task1'}`}>{p.mode === 'test' ? 'Full test' : 'Reading'}</span>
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

/* ═══════════════════ Làm 1 bài đọc / 1 đề đủ ═══════════════════ */

function PassageView({ id, onClose }) {
  const [p, setP] = useState(null)
  const [error, setError] = useState('')
  const [answers, setAnswers] = useState({})
  const [mode, setMode] = useState('doing')      // doing | review
  const [shownAttempt, setShownAttempt] = useState(null)
  const [seconds, setSeconds] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [highlight, setHighlight] = useState(null)   // { label, text }
  const [cur, setCur] = useState(0)                   // passage đang xem (đề đủ)
  const passageRef = useRef(null)
  const questionsRef = useRef(null)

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
  const passages = passagesOf(d)
  const pc = passages[Math.min(cur, passages.length - 1)]
  const allQs = passages.flatMap(x => x.groups.flatMap(g => g.questions))
  const allNums = allQs.flatMap(numsOf)
  const total = allNums.length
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

  const redo = () => { setAnswers({}); setSeconds(0); setHighlight(null); setCur(0); setMode('doing') }

  const goPassage = (i) => {
    setCur(i); setHighlight(null)
    passageRef.current?.scrollTo({ top: 0 }); questionsRef.current?.scrollTo({ top: 0 })
  }

  const showEvidence = (q) => {
    const key = (q.evidence || '').toLowerCase().slice(0, 40)
    const pi = passages.findIndex(x => x.groups.some(g => g.questions.includes(q)))
    const para = passages[pi]?.paragraphs.find(x => x.text.toLowerCase().includes(key))
    if (pi >= 0 && pi !== cur) setCur(pi)
    setHighlight({ label: para?.label, text: q.evidence })
    setTimeout(() => passageRef.current?.querySelector('mark.rd-evidence')?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 80)
  }

  const jumpTo = (n) => {
    const pi = passages.findIndex(x => x.groups.some(g => g.questions.some(q => numsOf(q).includes(n))))
    if (pi !== cur) goPassage(pi)
    setTimeout(() => questionsRef.current?.querySelector(`[data-q="${n}"], [data-q2="${n}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 80)
  }

  const valueOf = n => (review ? shownAttempt?.answers?.[String(n)] : answers[n]) || ''
  const res = shownAttempt?.result
  const ctx = { valueOf, set, review, resultByN, onEvidence: showEvidence, paragraphs: pc.paragraphs }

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
                <span key={t} className={s.correct === s.total ? 'ok' : ''}>{TYPE_LABEL[t] || t}: <b>{s.correct}/{s.total}</b></span>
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

        {passages.length > 1 && (
          <div className="rd-ptabs">
            {passages.map((x, i) => {
              const qs = x.groups.flatMap(g => g.questions).flatMap(numsOf)
              const done = qs.filter(n => valueOf(n)).length
              return (
                <button key={i} className={`rd-ptab ${i === cur ? 'on' : ''}`} onClick={() => goPassage(i)}>
                  <b>Passage {i + 1}</b>
                  <span>Câu {qs[0]}–{qs.at(-1)} · {review ? `${qs.filter(n => resultByN[n]?.correct).length}/${qs.length} đúng` : `${done}/${qs.length}`}</span>
                </button>
              )
            })}
          </div>
        )}

        <div className="rd-split">
          <article className="rd-passage" ref={passageRef} data-vocab-select>
            {passages.length > 1 && <div className="rd-pnum">Reading Passage {cur + 1}</div>}
            <h2>{pc.title}</h2>
            <p className="wr-muted-sm rd-hint">Mẹo: bôi đen một từ hoặc cụm từ để tra nghĩa và lưu vào kho từ vựng.</p>
            {pc.paragraphs.map(par => (
              <p key={par.label} className={`rd-para ${highlight?.label === par.label ? 'focus' : ''}`}>
                <span className="rd-label">{par.label}</span>
                <Highlighted text={par.text} mark={highlight?.label === par.label ? highlight.text : null} />
              </p>
            ))}
          </article>

          <section className="rd-questions" ref={questionsRef} data-vocab-select>
            {pc.groups.map((g, gi) => {
              const first = g.questions[0].n, last = numsOf(g.questions.at(-1)).at(-1)
              return (
                <div key={`${cur}-${gi}`} className="rd-group">
                  <h3>Questions {first}{last !== first ? `–${last}` : ''} <span>{TYPE_LABEL[g.type] || g.type}</span></h3>
                  <p className="rd-instr">{g.instructions}</p>
                  <Group g={g} ctx={ctx} />
                </div>
              )
            })}
            {passages.length > 1 && cur < passages.length - 1 && (
              <button className="wr-btn wr-btn--ghost rd-submit-bottom" onClick={() => goPassage(cur + 1)}>Sang Passage {cur + 2} →</button>
            )}
            {!review && (passages.length === 1 || cur === passages.length - 1) && (
              <button className="wr-btn wr-btn--primary rd-submit-bottom" disabled={submitting} onClick={submit}>
                {submitting ? <><Spinner /> Đang chấm…</> : `Nộp bài (${answered}/${total})`}
              </button>
            )}
          </section>
        </div>

        {total > 14 && (
          <nav className="rd-qnav" aria-label="Chuyển nhanh tới câu">
            {allNums.map(n => {
              const r = resultByN[n]
              return (
                <button key={n} onClick={() => jumpTo(n)}
                  className={review ? (r?.correct ? 'ok' : 'bad') : valueOf(n) ? 'done' : ''}>{n}</button>
              )
            })}
          </nav>
        )}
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

/* ─── Nhóm câu hỏi ─── */

const optionsOf = g => g.headings || g.options || g.endings || g.box || []

function answerLabel(g, q) {
  if (g.type === 'multi') return (q.answers || []).map(a => `${a}. ${q.options['ABCDE'.indexOf(a)]}`).join(' · ')
  if (g.type === 'mcq') return `${q.answer}. ${q.options['ABCD'.indexOf(q.answer)]}`
  if (['features', 'endings', 'summary_box'].includes(g.type)) return `${q.answer}. ${optionsOf(g)[LETTERS.indexOf(q.answer)] || ''}`
  if (g.type === 'headings') return `${q.answer}. ${g.headings[ROMAN.indexOf(q.answer)] || ''}`
  return q.answer
}

function Group({ g, ctx }) {
  const { valueOf } = ctx
  // Dạng có "hộp" lựa chọn dùng chung: in danh sách trước các câu
  const box = g.type === 'headings' ? (
    <ol className="rd-headings">{g.headings.map((h, i) => <li key={i}><b>{ROMAN[i]}</b> {h}</li>)}</ol>
  ) : g.type === 'features' ? (
    <div className="rd-box"><div className="rd-box-title">{g.optionsTitle}</div>
      <ol className="rd-headings">{g.options.map((o, i) => <li key={i}><b>{LETTERS[i]}</b> {o}</li>)}</ol></div>
  ) : g.type === 'endings' ? (
    <ol className="rd-headings">{g.endings.map((o, i) => <li key={i}><b>{LETTERS[i]}</b> {o}</li>)}</ol>
  ) : null

  if (g.type === 'diagram') {
    const nOf = Object.fromEntries(g.questions.map(q => [q.part, q.n]))
    const ans = ctx.review ? Object.fromEntries(g.questions.map(q => [q.n, q.answer])) : {}
    return (
      <>
        <LabelDiagram title={g.title} links={g.links} review={ctx.review} answers={ans}
          parts={g.parts.map((p, i) => ({ ...p, id: i, n: nOf[i] }))} />
        <div className="rd-diagram-answers">
          {g.questions.map(q => (
            <div key={q.n} className="rd-diagram-ans"><WithGap text={g.parts[q.part]?.label || '______'} q={q} g={g} ctx={ctx} /></div>
          ))}
        </div>
        {ctx.review && <div className="rd-fb-list">{g.questions.map(q => (
          <Feedback key={q.n} g={g} q={q} value={valueOf(q.n)} result={ctx.resultByN[q.n]} onEvidence={() => ctx.onEvidence(q)} numbered />
        ))}</div>}
      </>
    )
  }
  if (['summary', 'summary_box', 'notes', 'table', 'flow'].includes(g.type)) {
    return (
      <>
        {g.title && <div className="rd-fill-title">{g.title}</div>}
        <FillVisual g={g} ctx={ctx} />
        {g.type === 'summary_box' && (
          <div className="rd-wordbox">{g.box.map((w, i) => <span key={i}><b>{LETTERS[i]}</b> {w}</span>)}</div>
        )}
        {ctx.review && <div className="rd-fb-list">{g.questions.map(q => (
          <Feedback key={q.n} g={g} q={q} value={valueOf(q.n)} result={ctx.resultByN[q.n]} onEvidence={() => ctx.onEvidence(q)} numbered />
        ))}</div>}
      </>
    )
  }
  return (
    <>
      {box}
      {g.questions.map(q => (
        <Question key={q.n} g={g} q={q} ctx={ctx} />
      ))}
    </>
  )
}

function Blank({ q, g, ctx, wide }) {
  const value = ctx.valueOf(q.n)
  const r = ctx.resultByN[q.n]
  const cls = ctx.review ? (r?.correct ? 'ok' : 'bad') : ''
  if (g.type === 'summary_box') {
    return (
      <span className={`rd-gap ${cls}`} data-q={q.n}>
        <b className="rd-gap-n">{q.n}</b>
        <select value={value} disabled={ctx.review} onChange={e => ctx.set(q.n, e.target.value)}>
          <option value="">—</option>
          {g.box.map((_, i) => <option key={i} value={LETTERS[i]}>{LETTERS[i]}</option>)}
        </select>
      </span>
    )
  }
  return (
    <span className={`rd-gap ${cls}`} data-q={q.n}>
      <b className="rd-gap-n">{q.n}</b>
      <input className={`rd-blank ${wide ? 'rd-blank--wide' : ''}`} value={value} disabled={ctx.review} spellCheck={false}
        onChange={e => ctx.set(q.n, e.target.value)} placeholder="…" />
    </span>
  )
}

function WithGap({ text, q, g, ctx }) {
  const [a, b] = text.split('______')
  return <>{a}<Blank q={q} g={g} ctx={ctx} />{b}</>
}

function FillVisual({ g, ctx }) {
  if (g.type === 'summary' || g.type === 'summary_box') {
    return (
      <p className="rd-summary-text">
        {g.questions.map(q => <span key={q.n}><WithGap text={q.sentence} q={q} g={g} ctx={ctx} />{' '}</span>)}
      </p>
    )
  }
  if (g.type === 'flow') {
    return (
      <div className="rd-flow">
        {g.questions.map((q, i) => (
          <div key={q.n} className="rd-flow-item">
            {i > 0 && <div className="rd-flow-arrow" aria-hidden="true">↓</div>}
            <div className="rd-flow-box"><WithGap text={q.sentence} q={q} g={g} ctx={ctx} /></div>
          </div>
        ))}
      </div>
    )
  }
  if (g.type === 'table') {
    return (
      <div className="rd-table-wrap">
        <table className="rd-table">
          <thead><tr>{g.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
          <tbody>
            {g.questions.map(q => (
              <tr key={q.n}>
                {q.cells.map((c, i) => <td key={i}>{c.includes('______') ? <WithGap text={c} q={q} g={g} ctx={ctx} /> : c}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }
  // notes: gom theo tiêu đề nhỏ
  let lastHead = null
  return (
    <div className="rd-notes">
      {g.questions.map(q => {
        const head = q.heading && q.heading !== lastHead ? q.heading : null
        if (q.heading) lastHead = q.heading
        return (
          <div key={q.n}>
            {head && <div className="rd-notes-head">{head}</div>}
            <div className="rd-notes-line"><WithGap text={q.sentence.replace(/^[•\-–]\s*/, '')} q={q} g={g} ctx={ctx} /></div>
          </div>
        )
      })}
    </div>
  )
}

function Feedback({ g, q, value, result, onEvidence, numbered }) {
  if (!result) return null
  const ok = result.correct
  return (
    <div className={`rd-feedback ${numbered ? 'rd-feedback--row' : ''}`}>
      <div className="rd-fb-line">
        {numbered && <span className="rd-q-n rd-q-n--sm">{q.n}</span>}
        {ok ? <span className="rd-fb-ok">✓ Đúng</span> : <span className="rd-fb-bad">✗ {value ? `Bạn chọn: ${value}` : 'Bỏ trống'}</span>}
        {!ok && <span>Đáp án: <b>{answerLabel(g, q)}</b></span>}
        {q.evidence && <button className="wr-link-btn" onClick={onEvidence}>Xem trong bài</button>}
      </div>
      {q.explain && <div className="rd-fb-explain">{q.explain}</div>}
    </div>
  )
}

function Choices({ list, value, onChange, review, answer }) {
  return (
    <div className="rd-choices">
      {list.map(c => (
        <button key={c} disabled={review}
          className={`rd-choice ${value === c ? 'sel' : ''} ${review && answer === c ? 'right' : ''}`}
          onClick={() => onChange(value === c ? '' : c)}>{c}</button>
      ))}
    </div>
  )
}

function LetterSelect({ n, value, onChange, review, placeholder }) {
  return (
    <select value={value} disabled={review} onChange={e => onChange(e.target.value)}>
      <option value="">{placeholder}</option>
      {Array.from({ length: n }, (_, i) => <option key={i} value={LETTERS[i]}>{LETTERS[i]}</option>)}
    </select>
  )
}

function Question({ g, q, ctx }) {
  const { review, resultByN, paragraphs } = ctx
  const value = ctx.valueOf(q.n)
  const onChange = v => ctx.set(q.n, v)
  const result = resultByN[q.n]
  const cls = review ? (result?.correct ? 'ok' : 'bad') : ''

  let body
  if (g.type === 'tfng' || g.type === 'ynng') {
    body = (
      <>
        <p className="rd-q-text">{q.statement}</p>
        <Choices list={g.type === 'tfng' ? ['TRUE', 'FALSE', 'NOT GIVEN'] : ['YES', 'NO', 'NOT GIVEN']}
          value={value} onChange={onChange} review={review} answer={q.answer} />
      </>
    )
  } else if (g.type === 'multi') {
    const picked = [ctx.valueOf(q.n), ctx.valueOf(q.n2)].filter(Boolean)
    const toggle = L => {
      const next = picked.includes(L) ? picked.filter(x => x !== L) : picked.length < 2 ? [...picked, L].sort() : picked
      ctx.set(q.n, next[0] || ''); ctx.set(q.n2, next[1] || '')
    }
    const ok2 = resultByN[q.n2]
    const cls2 = review ? ((result?.correct && ok2?.correct) ? 'ok' : (result?.correct || ok2?.correct) ? 'half' : 'bad') : ''
    return (
      <div className={`rd-q ${cls2}`} data-q={q.n} data-q2={q.n2}>
        <span className="rd-q-n rd-q-n--pair">{q.n}–{q.n2}</span>
        <div className="rd-q-body">
          <p className="rd-q-text">{q.question} <small className="wr-muted-sm">(chọn 2)</small></p>
          <div className="rd-options">
            {q.options.map((o, i) => {
              const L = 'ABCDE'[i]
              return (
                <label key={L} className={`rd-option ${picked.includes(L) ? 'sel' : ''} ${review && q.answers?.includes(L) ? 'right' : ''}`}>
                  <input type="checkbox" checked={picked.includes(L)} disabled={review || (!picked.includes(L) && picked.length >= 2)} onChange={() => toggle(L)} />
                  <b>{L}</b> {o}
                </label>
              )
            })}
          </div>
          {review && result && (
            <div className="rd-feedback">
              <div className="rd-fb-line">
                <span className={result.correct && ok2?.correct ? 'rd-fb-ok' : 'rd-fb-bad'}>
                  {[result, ok2].filter(x => x?.correct).length}/2 điểm{picked.length ? ` · Bạn chọn: ${picked.join(', ')}` : ' · Bỏ trống'}
                </span>
                <span>Đáp án: <b>{answerLabel(g, q)}</b></span>
                {q.evidence && <button className="wr-link-btn" onClick={() => ctx.onEvidence(q)}>Xem trong bài</button>}
              </div>
              {q.explain && <div className="rd-fb-explain">{q.explain}</div>}
            </div>
          )}
        </div>
      </div>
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
  } else if (g.type === 'info' || g.type === 'features' || g.type === 'endings') {
    const n = g.type === 'info' ? paragraphs.length : optionsOf(g).length
    body = (
      <div className="rd-q-inline rd-q-inline--match">
        <span className="rd-q-text">{g.type === 'endings' ? q.start : q.statement}</span>
        <LetterSelect n={n} value={value} onChange={onChange} review={review}
          placeholder={g.type === 'info' ? '— đoạn —' : '— chọn —'} />
      </div>
    )
  } else if (g.type === 'short') {
    body = (
      <div className="rd-q-short">
        <p className="rd-q-text">{q.question}</p>
        <input className="rd-blank rd-blank--wide" value={value} disabled={review} spellCheck={false}
          onChange={e => onChange(e.target.value)} placeholder="câu trả lời…" />
      </div>
    )
  } else {                                     // completion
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
    <div className={`rd-q ${cls}`} data-q={q.n}>
      <span className="rd-q-n">{q.n}</span>
      <div className="rd-q-body">
        {body}
        {review && <Feedback g={g} q={q} value={value} result={result} onEvidence={() => ctx.onEvidence(q)} />}
      </div>
    </div>
  )
}

