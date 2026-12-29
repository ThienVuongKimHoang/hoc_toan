import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as ls from '../store/listeningStore.js'
import { BandChip } from '../components/IeltsGrade.jsx'
import VocabSelectPopover from '../components/vocab/VocabSelectPopover.jsx'
import { blockReload } from '../realtime/reloadGuard.js'
import { DictationCard, DictationList, DictationView } from '../components/listening/Dictation.jsx'
import '../components/writing/writing.css'
import LabelDiagram from '../components/LabelDiagram.jsx'
import '../components/reading/reading.css'
import '../components/listening/listening.css'

// Luyện Listening IELTS — thử nghiệm riêng tư (cùng tài khoản với Writing/Reading).
// AI ra đề đúng khuôn 4 Part (mỗi Part 10 câu), giọng đọc nhiều chất giọng. Làm bài như thi
// thật: 30 giây đọc câu hỏi trước mỗi Part, audio phát MỘT lần, không tua. Nộp bài xong mới
// thấy đáp án, lời thoại, và bấm vào lời thoại để nghe lại đúng đoạn chứa đáp án.

const MODES = [
  ['full', 'Đề đầy đủ', '4 Part · 40 câu · ~30 phút'],
  ['1', 'Part 1', 'Hội thoại đời thường · form, ghi chú, bảng, trắc nghiệm, trả lời ngắn'],
  ['2', 'Part 2', 'Độc thoại · bản đồ, sơ đồ, trắc nghiệm, chọn 2, ghép nối, bảng'],
  ['3', 'Part 3', 'Thảo luận học thuật · trắc nghiệm, ghép nối, bảng, sơ đồ quy trình, trả lời ngắn'],
  ['4', 'Part 4', 'Bài giảng · ghi chú, bảng, sơ đồ quy trình, hoàn thành câu'],
]
const MODE_LABEL = Object.fromEntries(MODES.map(([id, label]) => [id, label]))
// Độ khó — khớp listening_practice.LEVELS ở server
const LEVELS = [
  ['standard', 'Cơ bản', 'Band 5.5–6.5 · đáp án có thể nhắc lại, đọc chậm hơn'],
  ['hard', 'Chuẩn', 'Band 7–7.5 · như đề Cambridge: nói 1 lần, nhiều bẫy, câu hỏi diễn đạt khác'],
  ['expert', 'Nâng cao', 'Band 8+ · khó hơn đề thật: nhanh hơn, bẫy gần như mọi câu, gần như không trùng chữ'],
]
const LEVEL_LABEL = Object.fromEntries(LEVELS.map(([id, label]) => [id, label]))
const TYPE_LABEL = {
  notes: 'Điền ghi chú', form: 'Điền form', table: 'Điền bảng', flow: 'Điền sơ đồ quy trình', sentence: 'Hoàn thành câu', mcq: 'Trắc nghiệm A–C', multi: 'Chọn 2 đáp án',
  matching: 'Ghép nối', map: 'Điền nhãn bản đồ', short: 'Trả lời ngắn', diagram: 'Điền nhãn sơ đồ',
}
const LETTERS = 'ABCDEFGHIJ'
const JOB_KEY = 'listening_job'
const REVIEW_SEC = 120          // thi trên máy: 2 phút kiểm tra lại sau Part cuối

const fmtDt = iso => iso ? new Date(iso).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''
const fmtTime = s => { s = Math.max(0, Math.floor(s || 0)); return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` }
const Spinner = () => <span className="wr-spinner" aria-hidden="true" />
const Back = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M19 12H5" /><path d="m12 19-7-7 7-7" /></svg>
)
const Headphones = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M3 18v-6a9 9 0 0 1 18 0v6" /><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z" /></svg>
)

// Câu hỏi của 1 nhóm (notes: các dòng có chỗ trống)
const questionsOf = g => g.type === 'notes' ? g.rows.filter(r => r.n != null) : g.questions
const lastN = g => { const qs = questionsOf(g); const q = qs.at(-1); return q ? q.n + (g.type === 'multi' ? 1 : 0) : 0 }
const partRange = p => {
  const ns = p.groups.flatMap(g => questionsOf(g).flatMap(q => g.type === 'multi' ? [q.n, q.n + 1] : [q.n]))
  return ns.length ? [Math.min(...ns), Math.max(...ns)] : [0, 0]
}

export default function ListeningPracticePage({ onBack }) {
  const [list, setList] = useState(null)
  const [openId, setOpenId] = useState(null)
  const [mode, setMode] = useState(() => localStorage.getItem('listening_mode') || 'full')
  const [level, setLevel] = useState(() => localStorage.getItem('listening_level') || 'hard')
  const [topic, setTopic] = useState('')
  const [job, setJob] = useState(null)          // { id, progress, message }
  const [error, setError] = useState('')
  const [dictList, setDictList] = useState(null)
  const [dict, setDict] = useState(null)          // { id, initial? } bộ chép chính tả đang mở

  const reload = useCallback(() => {
    ls.listTests().then(setList).catch(e => { setList([]); setError(e.message) })
    ls.listDictation().then(setDictList).catch(() => setDictList([]))
  }, [])
  useEffect(() => { reload() }, [reload])

  // Theo dõi tiến trình tạo đề; jobId lưu localStorage để F5 / mở lại trang vẫn theo tiếp
  useEffect(() => {
    const saved = localStorage.getItem(JOB_KEY)
    if (saved) setJob({ id: saved, progress: 0, message: 'Đang kiểm tra tiến trình…' })
  }, [])
  useEffect(() => {
    if (!job?.id) return
    let stop = false
    const tick = async () => {
      try {
        const s = await ls.getJob(job.id)
        if (stop) return
        if (s.status === 'done') {
          localStorage.removeItem(JOB_KEY); setJob(null); reload(); setOpenId(s.testId)
        } else if (s.status === 'error') {
          localStorage.removeItem(JOB_KEY); setJob(null); setError(`Không tạo được đề: ${s.error}`)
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
      const { jobId } = await ls.createTest(mode, mode === 'full' ? '' : topic.trim(), level)
      localStorage.setItem(JOB_KEY, jobId)
      setJob({ id: jobId, progress: 0, message: 'Đang bắt đầu…' })
      setTopic('')
    } catch (e) {
      setError(e.message)
    }
  }

  const remove = async (id) => {
    if (!window.confirm('Xoá đề nghe này cùng các lần làm?')) return
    try { await ls.deleteTest(id); reload() } catch (e) { setError(e.message) }
  }

  const removeDict = async (id) => {
    if (!window.confirm('Xoá bộ chép chính tả này?')) return
    try { await ls.deleteDictation(id); reload() } catch (e) { setError(e.message) }
  }

  if (dict) return <DictationView id={dict.id} initial={dict.initial} onClose={() => { setDict(null); reload() }} />
  if (openId) return <TestView id={openId} onClose={() => { setOpenId(null); reload() }} />

  return (
    <div className="wr-page">
      <div className="wr-container">
        <button className="wr-back" onClick={onBack}><Back /> Trang chủ</button>
        <header className="wr-hero">
          <span className="wr-eyebrow">IELTS Listening</span>
          <h1>Luyện Listening</h1>
          <p>AI ra đề theo đúng khuôn IELTS: 4 Part, mỗi Part 10 câu, nhiều giọng Anh – Úc – Mỹ – Ireland, có bẫy như đề thật
            (người nói tự sửa, nhắc nhiều phương án rồi loại). Làm như thi thật: 30 giây đọc câu hỏi, bài nghe chỉ phát
            <b> một lần</b>. Nộp bài để xem đáp án, lời thoại và nghe lại đúng đoạn chứa đáp án.</p>
        </header>

        <div className="rd-create">
          <div className="rd-types">
            <span>Chọn đề</span>
            {MODES.map(([id, label, desc]) => (
              <label key={id} className={`rd-type ${mode === id ? 'on' : ''}`} title={desc}>
                <input type="radio" name="li-mode" checked={mode === id} disabled={!!job}
                  onChange={() => { setMode(id); localStorage.setItem('listening_mode', id) }} />
                {label} <small className="rd-level-desc">{desc}</small>
              </label>
            ))}
          </div>
          <div className="rd-types">
            <span>Độ khó</span>
            {LEVELS.map(([id, label, desc]) => (
              <label key={id} className={`rd-type ${level === id ? 'on' : ''}`} title={desc}>
                <input type="radio" name="li-level" checked={level === id} disabled={!!job}
                  onChange={() => { setLevel(id); localStorage.setItem('listening_level', id) }} />
                {label} <small className="rd-level-desc">{desc}</small>
              </label>
            ))}
          </div>
          {mode !== 'full' && (
            <div className="wr-topic">
              <label htmlFor="li-topic">Tình huống / chủ đề <span>(không bắt buộc)</span></label>
              <input id="li-topic" value={topic} maxLength={120} disabled={!!job}
                placeholder={mode === '4' ? 'vd: history of chocolate, coral reefs… — để trống để AI chọn' : 'vd: booking a hotel, joining a gym… — để trống để AI chọn'}
                onChange={e => setTopic(e.target.value)} />
            </div>
          )}
          {job ? (
            <div className="li-job">
              <div className="li-job-head"><Spinner /> {job.message} <b>{job.progress}%</b></div>
              <div className="li-bar"><span style={{ width: `${Math.max(3, job.progress)}%` }} /></div>
              <div className="wr-muted-sm">AI viết kịch bản, ra câu hỏi, tự làm thử để loại câu mơ hồ rồi thu âm — đề đầy đủ mất khoảng 2–4 phút.
                Có thể rời trang, quay lại sẽ theo dõi tiếp.</div>
            </div>
          ) : (
            <button className="wr-btn wr-btn--primary" onClick={create}>Tạo đề mới</button>
          )}
        </div>

        {error && <div className="wr-error">{error}</div>}

        <DictationCard disabled={!!job} onCreated={s => setDict({ id: s.id, initial: s })} />
        <DictationList list={dictList} onOpen={id => setDict({ id })} onDelete={removeDict} />

        <section className="wr-history">
          <h3>Đề đã tạo</h3>
          {list == null ? <div className="wr-muted"><Spinner /> Đang tải…</div>
            : list.length === 0 ? <div className="wr-muted">Chưa có đề nào — tạo đề đầu tiên ở trên.</div>
              : (
                <ul>
                  {list.map(t => (
                    <li key={t.id} className="wr-history-item">
                      <button className="wr-history-main" onClick={() => setOpenId(t.id)}>
                        <span className="wr-tag li-tag">{MODE_LABEL[t.mode] || 'Listening'}</span>
                        <span className="wr-history-text">
                          <strong style={{ textTransform: 'none' }}>{t.title}</strong>
                          <span>{t.total} câu{t.level ? ` · ${LEVEL_LABEL[t.level] || t.level}` : ''} · {t.topic}</span>
                        </span>
                        <span className="wr-history-meta">
                          {t.lastScore != null ? <><span>{t.lastScore}/{t.total}</span><BandChip band={t.lastBand} size="sm" /></> : <span>Chưa làm</span>}
                          <span className="wr-muted-sm">{fmtDt(t.createdAt)}</span>
                        </span>
                      </button>
                      <button className="wr-icon-btn" title="Xoá" onClick={() => remove(t.id)}>
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><path d="M3 6h18" /><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" /><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" /></svg>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
        </section>
      </div>
    </div>
  )
}

/* ═══════════════════ Làm 1 đề ═══════════════════ */

function TestView({ id, onClose }) {
  const [t, setT] = useState(null)
  const [error, setError] = useState('')
  const [answers, setAnswers] = useState({})
  const [shownAttempt, setShownAttempt] = useState(null)
  const [urls, setUrls] = useState(null)            // part → blob URL
  const [tab, setTab] = useState(0)                 // Part đang xem câu hỏi
  const [submitting, setSubmitting] = useState(false)
  // Luồng thi: intro → reading (đếm ngược) → playing → … → checking (2 phút) ; review sau khi nộp
  const [phase, setPhase] = useState('intro')
  const [cur, setCur] = useState(0)                 // Part đang phát
  const [countdown, setCountdown] = useState(0)
  const [allowPause, setAllowPause] = useState(false)
  const [paused, setPaused] = useState(false)
  const [time, setTime] = useState({ t: 0, d: 0 })
  const [activeLine, setActiveLine] = useState(null) // review: { part, i }
  const audioRef = useRef(null)
  const transcriptRef = useRef(null)

  useEffect(() => {
    ls.getTest(id).then(d => {
      setT(d)
      if (d.attempts.length) { setPhase('review'); setShownAttempt(d.attempts.at(-1)) }
    }).catch(e => setError(e.message))
  }, [id])

  // Tải audio của mọi Part trước khi bắt đầu (tránh chờ giữa các Part)
  useEffect(() => {
    if (!t) return
    let alive = true
    const made = []
    Promise.all(t.data.parts.map(p => ls.fetchAudio(id, p.part).then(u => { made.push(u); return [p.part, u] })))
      .then(pairs => { if (alive) setUrls(Object.fromEntries(pairs)) })
      .catch(e => alive && setError(e.message))
    return () => { alive = false; made.forEach(u => URL.revokeObjectURL(u)) }
  }, [t?.id])    // eslint-disable-line react-hooks/exhaustive-deps

  const parts = t?.data.parts || []
  const review = phase === 'review'
  const doing = !review && phase !== 'intro'

  // Đếm ngược thời gian đọc câu hỏi / kiểm tra lại
  useEffect(() => {
    if (phase !== 'reading' && phase !== 'checking') return
    if (countdown <= 0) {
      if (phase === 'reading') setPhase('playing')
      return
    }
    const h = setTimeout(() => setCountdown(c => c - 1), 1000)
    return () => clearTimeout(h)
  }, [phase, countdown])

  // Bắt đầu phát khi vào phase playing
  useEffect(() => {
    if (phase !== 'playing' || !urls) return
    const a = audioRef.current
    a.src = urls[parts[cur].part]
    a.currentTime = 0
    setPaused(false)
    a.play().catch(() => setPaused(true))     // trình duyệt chặn tự phát → hiện nút Tiếp tục
  }, [phase, cur, urls])   // eslint-disable-line react-hooks/exhaustive-deps

  // Review: trình phát (có tua) luôn nạp audio của Part đang xem
  useEffect(() => {
    if (!review || !urls || !parts[tab]) return
    const a = audioRef.current, u = urls[parts[tab].part]
    if (a.src !== u) { a.pause(); a.src = u }
  }, [review, urls, tab])   // eslint-disable-line react-hooks/exhaustive-deps

  const onEnded = () => {
    if (review) return
    if (cur + 1 < parts.length) {
      setCur(cur + 1); setTab(cur + 1); setCountdown(t.data.readingTime || 30); setPhase('reading')
    } else {
      setCountdown(REVIEW_SEC); setPhase('checking')
    }
  }

  const start = () => {
    setCur(0); setTab(0); setCountdown(t.data.readingTime || 30); setPhase('reading')
    audioRef.current?.load()       // "mở khoá" audio trong cú bấm của người dùng
  }

  const dirty = doing || (phase === 'intro' && Object.values(answers).some(Boolean))
  useEffect(() => (dirty || submitting ? blockReload('listening-doing') : undefined), [dirty, submitting])

  const resultByN = useMemo(() => {
    const m = {}
    for (const it of shownAttempt?.result?.items || []) m[it.n] = it
    return m
  }, [shownAttempt])

  // Review: dòng lời thoại đang phát
  const onTime = () => {
    const a = audioRef.current
    setTime({ t: a.currentTime, d: a.duration || parts[cur]?.duration || 0 })
    if (review) {
      const lines = parts[tab]?.lines || []
      const i = lines.findIndex(l => a.currentTime >= l.start && a.currentTime < l.end + 0.3)
      if (i >= 0 && (activeLine?.part !== tab || activeLine?.i !== i)) setActiveLine({ part: tab, i })
    }
  }

  if (error) return (
    <div className="wr-page"><div className="wr-container">
      <button className="wr-back" onClick={onClose}><Back /> Danh sách đề</button>
      <div className="wr-error">{error}</div>
    </div></div>
  )
  if (!t) return <div className="wr-page"><div className="wr-container wr-muted"><Spinner /> Đang tải đề…</div></div>

  const total = t.data.total
  const answered = Object.values(answers).filter(Boolean).length
  const set = (n, v) => setAnswers(a => ({ ...a, [n]: v }))
  const valueOf = n => (review ? shownAttempt?.answers?.[String(n)] : answers[n]) || ''
  const res = shownAttempt?.result

  const submit = async () => {
    const playing = phase === 'reading' || phase === 'playing'
    const msg = playing ? 'Bài nghe chưa phát xong. Nộp bài luôn?'
      : answered < total ? `Bạn mới làm ${answered}/${total} câu. Nộp bài luôn?` : null
    if (msg && !window.confirm(msg)) return
    setSubmitting(true)
    try {
      audioRef.current?.pause()
      const nt = await ls.submitTest(t.id, answers)
      setT(nt)
      setShownAttempt(nt.attempts.at(-1))
      setPhase('review')
      setTab(0)
      window.scrollTo({ top: 0, behavior: 'smooth' })
    } catch (e) {
      setError(e.message)
    } finally {
      setSubmitting(false)
    }
  }

  const redo = () => {
    audioRef.current?.pause()
    setAnswers({}); setActiveLine(null); setCur(0); setTab(0); setPhase('intro')
  }

  // Review: nghe lại từ một dòng
  const playFrom = (partIdx, lineNo) => {
    const p = parts[partIdx]
    const ln = p.lines?.[lineNo - 1]
    if (!ln || !urls) return
    setTab(partIdx)
    const a = audioRef.current
    const go = () => { a.currentTime = Math.max(0, ln.start - 0.6); a.play().catch(() => {}) }
    if (a.src !== urls[p.part]) { a.src = urls[p.part]; a.addEventListener('loadedmetadata', go, { once: true }) } else go()
    setActiveLine({ part: partIdx, i: lineNo - 1 })
    setTimeout(() => transcriptRef.current?.querySelector('.li-line.on')?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 80)
  }

  const switchTab = (i) => { setTab(i); setActiveLine(null) }

  const p = parts[tab]
  const [from, to] = partRange(p)

  return (
    <div className="wr-page rd-page">
      <div className="wr-container wr-container--wide">
        <div className="rd-topbar">
          <button className="wr-back" onClick={() => { audioRef.current?.pause(); onClose() }}><Back /> Danh sách đề</button>
          {!review ? (
            <div className="rd-status">
              <span className="wr-muted-sm">{answered}/{total} câu</span>
              <button className="wr-btn wr-btn--primary" disabled={submitting || phase === 'intro'} onClick={submit}>
                {submitting ? <><Spinner /> Đang chấm…</> : 'Nộp bài'}
              </button>
            </div>
          ) : (
            <div className="rd-status"><button className="wr-btn wr-btn--ghost" onClick={redo}>Làm lại</button></div>
          )}
        </div>

        <audio ref={audioRef} preload="auto" onEnded={onEnded} onTimeUpdate={onTime} onLoadedMetadata={onTime}
          onPause={() => setPaused(true)} onPlay={() => setPaused(false)}
          controls={review} className={review ? 'li-audio' : 'li-audio-hidden'} />

        {phase === 'intro' && (
          <div className="li-intro">
            <h2>{t.data.title}</h2>
            <p className="wr-muted-sm">{total} câu · {parts.length} Part · {fmtTime(parts.reduce((a, x) => a + (x.duration || 0), 0))} audio</p>
            <ul>
              <li>Trước mỗi Part có <b>{t.data.readingTime || 30} giây</b> đọc câu hỏi.</li>
              <li>Bài nghe chỉ phát <b>một lần</b>, không tua lại — điền đáp án ngay khi nghe.</li>
              <li>Câu điền từ phải <b>đúng chính tả</b> và đúng giới hạn số từ ghi trong đề.</li>
              {parts.length > 1 && <li>Sau Part cuối có 2 phút kiểm tra lại rồi nộp bài.</li>}
            </ul>
            <label className="li-check">
              <input type="checkbox" checked={allowPause} onChange={e => setAllowPause(e.target.checked)} />
              Chế độ luyện tập: cho phép tạm dừng
            </label>
            <button className="wr-btn wr-btn--primary" disabled={!urls} onClick={start}>
              {urls ? <><Headphones /> Bắt đầu nghe</> : <><Spinner /> Đang tải âm thanh…</>}
            </button>
          </div>
        )}

        {doing && (
          <div className="li-player">
            {phase === 'reading' && (
              <>
                <span className="li-player-label">{`Part ${parts[cur].part}`} — đọc trước câu hỏi {partRange(parts[cur]).join('–')}</span>
                <span className="li-count">{countdown}s</span>
                <button className="wr-btn wr-btn--ghost" onClick={() => setCountdown(0)}>Nghe luôn</button>
              </>
            )}
            {phase === 'playing' && (
              <>
                <span className="li-player-label"><span className="li-live" /> Part {parts[cur].part} đang phát</span>
                <div className="li-bar li-bar--grow"><span style={{ width: `${time.d ? (time.t / time.d) * 100 : 0}%` }} /></div>
                <span className="li-count">{fmtTime(time.t)} / {fmtTime(time.d)}</span>
                {(allowPause || paused) && (
                  <button className="wr-btn wr-btn--ghost" onClick={() => (paused ? audioRef.current.play() : audioRef.current.pause())}>
                    {paused ? 'Tiếp tục' : 'Tạm dừng'}
                  </button>
                )}
              </>
            )}
            {phase === 'checking' && (
              <>
                <span className="li-player-label">Hết bài nghe — kiểm tra lại đáp án rồi nộp bài</span>
                <span className={`li-count ${countdown <= 0 ? 'over' : ''}`}>{fmtTime(countdown)}</span>
              </>
            )}
          </div>
        )}

        {review && res && (
          <div className="rd-summary">
            <BandChip band={res.band} size="lg" />
            <div className="rd-summary-main">
              <div className="rd-score">{res.score}/{res.total} câu đúng</div>
              <div className="wr-muted-sm">Band ước tính (quy đổi theo thang 40 câu IELTS Listening) · {fmtDt(shownAttempt.createdAt)}</div>
            </div>
            <div className="rd-bytype">
              {Object.entries(res.byPart).map(([k, s]) => (
                <span key={k} className={s.correct === s.total ? 'ok' : ''}>Part {k}: <b>{s.correct}/{s.total}</b></span>
              ))}
            </div>
            {t.attempts.length > 1 && (
              <div className="rd-attempts">
                {t.attempts.map((a, i) => (
                  <button key={a.id} className={`wr-essay-pill ${a.id === shownAttempt.id ? 'active' : ''}`} onClick={() => setShownAttempt(a)}>
                    Lần {i + 1}: {a.result.score}/{a.result.total}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {phase !== 'intro' && parts.length > 1 && (
          <div className="li-tabs">
            {parts.map((x, i) => (
              <button key={x.part} className={`li-tab ${tab === i ? 'on' : ''} ${doing && cur === i && phase !== 'checking' ? 'live' : ''}`} onClick={() => switchTab(i)}>
                Part {x.part} <small>{partRange(x).join('–')}</small>
              </button>
            ))}
          </div>
        )}

        {phase !== 'intro' && p && (
          <div className={review ? 'rd-split' : 'li-single'}>
            {review && (
              <article className="rd-passage li-transcript" ref={transcriptRef} data-vocab-select>
                <h2>{p.title}</h2>
                <p className="wr-muted-sm rd-hint">Bấm vào một câu để nghe lại từ đó. Bôi đen từ để tra nghĩa và lưu vào kho từ.</p>
                {(p.lines || []).map((ln, i) => {
                  const sp = p.speakers?.find(s => s.id === ln.speaker)
                  return (
                    <p key={i} className={`li-line ${activeLine?.part === tab && activeLine.i === i ? 'on' : ''}`}
                      onClick={() => { if (!window.getSelection()?.toString()) playFrom(tab, i + 1) }}>
                      {(i === 0 || p.lines[i - 1].speaker !== ln.speaker) && <span className="li-speaker">{sp?.name || ln.speaker}</span>}
                      {ln.text}
                    </p>
                  )
                })}
              </article>
            )}
            <section className="rd-questions" data-vocab-select={review ? '' : undefined}>
              <h2 className="li-part-title">Part {p.part} <span>Questions {from}–{to}</span></h2>
              {p.groups.map((g, gi) => (
                <Group key={gi} g={g} part={p} review={review} valueOf={valueOf} set={set}
                  resultByN={resultByN} onListen={line => playFrom(tab, line)} />
              ))}
              {!review && phase !== 'intro' && (
                <button className="wr-btn wr-btn--primary rd-submit-bottom" disabled={submitting} onClick={submit}>
                  {submitting ? <><Spinner /> Đang chấm…</> : `Nộp bài (${answered}/${total})`}
                </button>
              )}
            </section>
          </div>
        )}
      </div>
      <VocabSelectPopover source="listening" />
    </div>
  )
}

/* ═══════════════════ Câu hỏi ═══════════════════ */

// Các dạng điền từ: form, ghi chú có tiêu đề, bảng, sơ đồ quy trình, hoàn thành câu (đều là nhóm "notes")
function FillGroup({ g, review, valueOf, set, resultByN, fb }) {
  const cell = (r, i, cls = 'li-note-row') => {
    if (r.n == null) return <div key={i} className={`${cls}${r.heading || r.label ? ' li-note-head' : ''}`}>{r.text}</div>
    const [a, b] = r.text.split('______')
    const res = resultByN[r.n]
    return (
      <div key={i} className={`${cls} ${review ? (res?.correct ? 'ok' : 'bad') : ''}`}>
        {a}
        <span className="li-gap">
          <b>{r.n}</b>
          <input className="rd-blank" value={valueOf(r.n)} disabled={review} spellCheck={false} autoComplete="off"
            onChange={e => set(r.n, e.target.value)} />
        </span>
        {b}
        {fb(r)}
      </div>
    )
  }
  if (g.format === 'table') {
    const nRow = Math.max(-1, ...g.rows.map(r => r.r)) + 1
    const nCol = Math.max(g.columns?.length || 0, ...g.rows.map(r => r.c + 1))
    const at = {}
    g.rows.forEach((r, i) => { at[`${r.r}-${r.c}`] = [r, i] })
    return (
      <div className="li-table-wrap">
        {g.title && <div className="li-notes-title">{g.title}</div>}
        <table className="li-table">
          {g.columns?.some(Boolean) && (
            <thead><tr>{Array.from({ length: nCol }, (_, c) => <th key={c}>{g.columns[c] || ''}</th>)}</tr></thead>
          )}
          <tbody>
            {Array.from({ length: nRow }, (_, ri) => (
              <tr key={ri}>{Array.from({ length: nCol }, (_, c) => {
                const x = at[`${ri}-${c}`]
                const above = at[`${ri - 1}-${c}`]
                // cùng mục với hàng trên (ô ngữ cảnh lặp lại) → để trống như ô gộp của đề in
                if (x && x[0].n == null && above && above[0].n == null && above[0].text === x[0].text) return <td key={c} className="li-cell-cont" />
                return <td key={c}>{x ? cell(x[0], x[1], 'li-cell') : null}</td>
              })}</tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }
  if (g.format === 'diagram') {
    const ans = review ? Object.fromEntries(g.rows.filter(r => r.n != null).map(r => [r.n, r.answer])) : {}
    return (
      <div className="li-diagram">
        <LabelDiagram title={g.title} links={g.links} review={review} answers={ans}
          parts={g.rows.map((r, i) => ({ id: r.pid ?? i, r: r.r, c: r.c, shape: r.shape, label: r.text, n: r.n }))} />
        <div className="li-diagram-answers">{g.rows.map((r, i) => (r.n != null ? cell(r, i, 'li-note-row li-diagram-ans') : null))}</div>
      </div>
    )
  }
  if (g.format === 'flow') {
    const boxes = []
    g.rows.forEach((r, i) => {
      const k = r.box ?? i
      if (!boxes.length || boxes.at(-1).k !== k) boxes.push({ k, rows: [] })
      boxes.at(-1).rows.push([r, i])
    })
    return (
      <div className="li-flow">
        {g.title && <div className="li-notes-title">{g.title}</div>}
        {boxes.map((b, bi) => (
          <div key={bi} className="li-flow-step">
            {bi > 0 && <div className="li-flow-arrow" aria-hidden="true">↓</div>}
            <div className="li-flow-box">{b.rows.map(([r, i]) => cell(r, i, 'li-flow-line'))}</div>
          </div>
        ))}
      </div>
    )
  }
  return (
    <div className={`li-notes${g.format === 'sentence' ? ' li-notes--sentences' : ''}`}>
      {g.title && <div className="li-notes-title">{g.title}</div>}
      {g.rows.map((r, i) => cell(r, i))}
    </div>
  )
}

function Group({ g, part, review, valueOf, set, resultByN, onListen }) {
  const qs = questionsOf(g)
  if (!qs.length) return null
  const first = qs[0].n, last = lastN(g)
  const fb = (q, n = q.n) => review && (
    <Feedback q={q} g={g} result={resultByN[n]} result2={g.type === 'multi' ? resultByN[n + 1] : null}
      value={valueOf(q.n)} onListen={() => onListen(q.line)} map={part.map} />
  )

  return (
    <div className="rd-group">
      <h3>Questions {first}{last !== first ? `–${last}` : ''} <span>{TYPE_LABEL[g.format] || TYPE_LABEL[g.type]}</span></h3>
      <p className="rd-instr">{g.instructions}</p>

      {g.type === 'notes' && <FillGroup g={g} review={review} valueOf={valueOf} set={set} resultByN={resultByN} fb={fb} />}

      {g.type === 'map' && <MapPlan map={part.map} review={review} />}

      {g.type === 'matching' && (
        <ol className="rd-headings li-options">
          {g.question && <p className="li-match-q">{g.question}</p>}
          {g.options.map((o, i) => <li key={i}><b>{LETTERS[i]}</b> {o}</li>)}
        </ol>
      )}

      {g.type !== 'notes' && qs.map(q => {
        const res = resultByN[q.n]
        const ok = g.type === 'multi' ? res?.correct && resultByN[q.n + 1]?.correct : res?.correct
        const v = valueOf(q.n)
        let body
        if (g.type === 'mcq') {
          body = (
            <>
              <p className="rd-q-text">{q.question}</p>
              <div className="rd-options">
                {q.options.map((o, i) => {
                  const L = 'ABC'[i]
                  return (
                    <label key={L} className={`rd-option ${v === L ? 'sel' : ''} ${review && q.answer === L ? 'right' : ''}`}>
                      <input type="radio" name={`q${q.n}`} checked={v === L} disabled={review} onChange={() => set(q.n, L)} />
                      <b>{L}</b> {o}
                    </label>
                  )
                })}
              </div>
            </>
          )
        } else if (g.type === 'multi') {
          const picked = v ? v.split(',') : []
          const toggle = L => {
            const next = picked.includes(L) ? picked.filter(x => x !== L) : picked.length < 2 ? [...picked, L] : picked
            set(q.n, next.sort().join(','))
          }
          body = (
            <>
              <p className="rd-q-text">{q.question}</p>
              <div className="rd-options">
                {q.options.map((o, i) => {
                  const L = 'ABCDE'[i]
                  return (
                    <label key={L} className={`rd-option ${picked.includes(L) ? 'sel' : ''} ${review && q.answers?.includes(L) ? 'right' : ''}`}>
                      <input type="checkbox" checked={picked.includes(L)} disabled={review || (!picked.includes(L) && picked.length >= 2)}
                        onChange={() => toggle(L)} />
                      <b>{L}</b> {o}
                    </label>
                  )
                })}
              </div>
            </>
          )
        } else {
          const letters = g.type === 'map' ? mapLetters(part.map) : LETTERS.slice(0, g.options.length).split('')
          body = (
            <div className="rd-q-inline">
              <span className="rd-q-text">{q.text}</span>
              <select value={v} disabled={review} onChange={e => set(q.n, e.target.value)}>
                <option value="">— chọn —</option>
                {letters.map(L => <option key={L} value={L}>{L}</option>)}
              </select>
            </div>
          )
        }
        return (
          <div key={q.n} className={`rd-q ${review ? (ok ? 'ok' : 'bad') : ''}`}>
            <span className={`rd-q-n ${g.type === 'multi' ? 'li-n2' : ''}`}>{g.type === 'multi' ? `${q.n}–${q.n + 1}` : q.n}</span>
            <div className="rd-q-body">{body}{fb(q)}</div>
          </div>
        )
      })}
    </div>
  )
}

function Feedback({ q, g, result, result2, value, onListen, map }) {
  if (!result) return null
  let ok = result.correct, answer
  if (g.type === 'notes') answer = q.answer + (q.alts?.length ? ` (chấp nhận: ${q.alts.join(', ')})` : '')
  else if (g.type === 'mcq') answer = `${q.answer}. ${q.options['ABC'.indexOf(q.answer)]}`
  else if (g.type === 'multi') {
    ok = result.correct && result2?.correct
    answer = q.answers.map(L => `${L}. ${q.options['ABCDE'.indexOf(L)]}`).join(' · ')
  } else if (g.type === 'matching') answer = `${q.answer}. ${g.options[LETTERS.indexOf(q.answer)]}`
  else answer = `${q.answer}${map?.key?.[q.answer] ? ` (${map.key[q.answer]})` : ''}`
  const partial = g.type === 'multi' && result.correct && !result2?.correct
  return (
    <div className="rd-feedback">
      <div className="rd-fb-line">
        {ok ? <span className="rd-fb-ok">✓ Đúng</span>
          : <span className="rd-fb-bad">{partial ? '½ Đúng 1/2' : '✗'} {value ? `Bạn chọn: ${value}` : 'Bỏ trống'}</span>}
        {!ok && <span>Đáp án: <b>{answer}</b></span>}
        {q.line && <button className="wr-link-btn" onClick={onListen}>▶ Nghe lại đoạn này</button>}
      </div>
      {q.explain && <div className="rd-fb-explain">{q.explain}</div>}
    </div>
  )
}

/* ═══════════════════ Bản đồ / sơ đồ ═══════════════════ */

const mapLetters = m => m.grid.flat().filter(c => /^[A-J]$/.test(c)).sort()

function wrap(text, max = 13) {
  const out = []
  let cur = ''
  for (const w of text.split(' ')) {
    if (cur && (cur + ' ' + w).length > max) { out.push(cur); cur = w } else cur = cur ? `${cur} ${w}` : w
  }
  if (cur) out.push(cur)
  return out.slice(0, 3)
}

function MapPlan({ map, review }) {
  if (!map) return null
  const rows = map.grid.length, cols = map.grid[0].length
  const W = 112, H = 70, G = 8, PAD = 26, RIGHT = 30     // lề phải rộng hơn cho mũi tên hướng Bắc
  const width = cols * W + (cols - 1) * G + PAD * 2 + RIGHT
  const height = rows * H + (rows - 1) * G + PAD * 2 + 22
  const gateX = PAD + Math.floor(cols / 2) * (W + G) + W / 2
  return (
    <figure className="li-map">
      <figcaption>{map.title}</figcaption>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={map.title}>
        <rect x="4" y="4" width={width - 8} height={height - 30} rx="14" className="li-map-site" />
        {map.grid.map((row, i) => row.map((c, j) => {
          const x = PAD + j * (W + G), y = PAD + i * (H + G)
          if (!c) return <rect key={`${i}-${j}`} x={x} y={y} width={W} height={H} rx="8" className="li-map-path" />
          const letter = /^[A-J]$/.test(c)
          const lines = letter ? [] : wrap(c)
          return (
            <g key={`${i}-${j}`}>
              <rect x={x} y={y} width={W} height={H} rx="8" className={letter ? 'li-map-letter' : 'li-map-place'} />
              {letter ? (
                <>
                  <circle cx={x + W / 2} cy={y + (review ? H / 2 - 8 : H / 2)} r="15" className="li-map-dot" />
                  <text x={x + W / 2} y={y + (review ? H / 2 - 8 : H / 2) + 6} textAnchor="middle" className="li-map-L">{c}</text>
                  {review && map.key?.[c] && <text x={x + W / 2} y={y + H - 9} textAnchor="middle" className="li-map-key">{map.key[c]}</text>}
                </>
              ) : lines.map((ln, k) => (
                <text key={k} x={x + W / 2} y={y + H / 2 + (k - (lines.length - 1) / 2) * 15 + 5} textAnchor="middle" className="li-map-name">{ln}</text>
              ))}
            </g>
          )
        }))}
        <g className="li-map-gate">
          <path d={`M${gateX} ${height - 6} L${gateX} ${height - 30}`} />
          <path d={`M${gateX - 7} ${height - 22} L${gateX} ${height - 31} L${gateX + 7} ${height - 22}`} />
          <text x={gateX + 12} y={height - 9}>Entrance</text>
        </g>
        <g className="li-map-north" transform={`translate(${width - 22}, 30)`}>
          <path d="M0 10 L0 -8 M-5 -2 L0 -9 L5 -2" />
          <text x="0" y="22" textAnchor="middle">N</text>
        </g>
      </svg>
    </figure>
  )
}
