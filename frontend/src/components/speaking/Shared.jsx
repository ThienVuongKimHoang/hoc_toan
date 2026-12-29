import { useEffect, useRef, useState } from 'react'
import * as ss from '../../store/speakingStore.js'

export const PART_LABEL = { 1: 'Part 1', 2: 'Part 2', 3: 'Part 3' }
export const KIND_LABEL = { p1: 'Part 1', p2: 'Part 2 · Cue card', p2f: 'Part 2 · Câu hỏi thêm', p3: 'Part 3' }

// Giám khảo đọc câu hỏi. autoPlay: phát ngay khi tải xong; onEnded: báo để bắt đầu ghi âm.
export function QuestionAudio({ setId, qId, autoPlay = false, onEnded, compact = false, label = 'Nghe câu hỏi', playingLabel = 'Giám khảo đang hỏi…' }) {
  const [url, setUrl] = useState(null)
  const [playing, setPlaying] = useState(false)
  const [err, setErr] = useState('')
  const audio = useRef(null)
  const ended = useRef(onEnded)
  ended.current = onEnded

  useEffect(() => {
    let alive = true, made = null
    setUrl(null); setErr('')
    ss.fetchQuestionAudio(setId, qId).then(u => {
      made = u
      if (!alive) return URL.revokeObjectURL(u)
      setUrl(u)
      const a = new Audio(u)
      a.onplay = () => setPlaying(true)
      a.onpause = () => setPlaying(false)
      a.onended = () => { setPlaying(false); ended.current?.() }
      audio.current = a
      if (autoPlay) a.play().catch(() => setErr('Trình duyệt chặn tự phát — bấm ▶ để nghe câu hỏi.'))
    }).catch(e => alive && setErr(e.message))
    return () => { alive = false; audio.current?.pause(); audio.current = null; if (made) URL.revokeObjectURL(made) }
  }, [setId, qId])    // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = () => {
    const a = audio.current
    if (!a) return
    if (playing) a.pause()
    else { a.currentTime = 0; a.play().catch(e => setErr(e.message)) }
  }
  return (
    <div className={`sp-qaudio${compact ? ' compact' : ''}`}>
      <button type="button" className="sp-chip-btn" onClick={toggle} disabled={!url}>
        {!url ? <span className="wr-spinner" /> : playing ? '❚❚' : '▶'} {playing ? playingLabel : label}
      </button>
      {playing && <span className="sp-wave"><i /><i /><i /><i /></span>}
      {err && <small className="sp-err-sm">{err}</small>}
    </div>
  )
}

export function CueCard({ cue }) {
  return (
    <div className="sp-cue">
      <b>{cue.title}.</b>
      <span>You should say:</span>
      <ul>{cue.points.map((p, i) => <li key={i}>{p}</li>)}</ul>
    </div>
  )
}

// Đếm ngược 1 phút chuẩn bị Part 2 (có ô ghi chú)
export function PrepTimer({ seconds = 60, onDone, notes, setNotes }) {
  const [left, setLeft] = useState(seconds)
  const done = useRef(onDone)
  done.current = onDone
  useEffect(() => {
    const t0 = Date.now()
    const id = setInterval(() => {
      const l = Math.max(0, seconds - Math.floor((Date.now() - t0) / 1000))
      setLeft(l)
      if (l === 0) { clearInterval(id); done.current?.() }
    }, 250)
    return () => clearInterval(id)
  }, [seconds])
  return (
    <div className="sp-prep">
      <div className="sp-prep-head">
        <span>Chuẩn bị</span><b>{left}s</b>
        <button className="sp-chip-btn" onClick={() => done.current?.()}>Nói luôn →</button>
      </div>
      <div className="sp-prep-bar"><span style={{ width: `${(left / seconds) * 100}%` }} /></div>
      <textarea value={notes} onChange={e => setNotes(e.target.value)} rows={4}
        placeholder="Ghi chú nhanh vài từ khoá (như được phát giấy nháp khi thi thật)…" />
    </div>
  )
}
