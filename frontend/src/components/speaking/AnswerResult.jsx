import { useEffect, useRef, useState } from 'react'
import * as ss from '../../store/speakingStore.js'
import { BandChip } from '../IeltsGrade.jsx'
import { fmtSec } from './Recorder.jsx'

// Kết quả 1 câu trả lời: 4 tiêu chí, transcript tô màu (ngập ngừng, chỗ ngắt, từ khó nghe),
// chỉ số do code đo, lỗi + cách sửa, bản nâng cấp câu của chính học viên, câu mẫu band 8 kèm audio.

export const CRITERIA = [
  ['fc', 'Fluency & Coherence', 'Trôi chảy & mạch lạc'],
  ['lr', 'Lexical Resource', 'Từ vựng'],
  ['gra', 'Grammar', 'Ngữ pháp'],
  ['pron', 'Pronunciation', 'Phát âm (ước lượng)'],
]

export function CriteriaRow({ criteria }) {
  return (
    <div className="sp-crit">
      {CRITERIA.map(([k, en, vi]) => (
        <div key={k} className="sp-crit-item">
          <BandChip band={criteria?.[k]} size="sm" />
          <div><b>{en}</b><small>{vi}</small></div>
        </div>
      ))}
    </div>
  )
}

// Nút phát audio lấy theo yêu cầu (blob URL, cần đăng nhập)
export function AudioButton({ load, label, className = '' }) {
  const [url, setUrl] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [playing, setPlaying] = useState(false)
  const audio = useRef(null)
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  const click = async () => {
    setErr('')
    if (playing) { audio.current?.pause(); return }
    let u = url
    if (!u) {
      setBusy(true)
      try { u = await load(); setUrl(u) } catch (e) { setErr(e.message); setBusy(false); return }
      setBusy(false)
    }
    if (!audio.current) {
      audio.current = new Audio()
      audio.current.onplay = () => setPlaying(true)
      audio.current.onpause = audio.current.onended = () => setPlaying(false)
    }
    if (audio.current.src !== u) audio.current.src = u
    audio.current.currentTime = 0
    audio.current.play().catch(e => setErr(e.message))
  }
  useEffect(() => () => audio.current?.pause(), [])
  return (
    <span className={`sp-audio-btn ${className}`}>
      <button type="button" className="sp-chip-btn" onClick={click} disabled={busy}>
        {busy ? <span className="wr-spinner" /> : playing ? '❚❚' : '▶'} {label}
      </button>
      {err && <small className="sp-err-sm">{err}</small>}
    </span>
  )
}

export function Transcript({ tokens }) {
  return (
    <p className="sp-trans">
      {tokens.map((t, i) => (
        <span key={i}>
          {t.p > 0 && <span className={`sp-pause${t.p >= 2 ? ' long' : ''}`} title="Khoảng ngắt">⏸ {t.p.toFixed(1)}s</span>}
          <span className={[t.f && 'sp-filler', t.r && 'sp-repeat', t.u && 'sp-unclear'].filter(Boolean).join(' ') || undefined}
            title={t.f ? 'Từ ngập ngừng' : t.r ? 'Lặp từ' : t.u ? 'Máy nghe không rõ đoạn này' : undefined}>{t.w}</span>{' '}
        </span>
      ))}
    </p>
  )
}

export function Metrics({ m, why }) {
  const [lo, hi] = m.goodLen || [0, 0]
  const lenCls = m.speech < lo ? 'lo' : m.speech > hi + 5 ? 'mid' : 'hi'
  const wpmCls = m.wpm < 95 ? 'lo' : m.wpm < 115 || m.wpm > 210 ? 'mid' : 'hi'
  return (
    <div className="sp-metrics">
      <div className={`sp-metric ${lenCls}`}><b>{fmtSec(m.speech)}</b><small>thời lượng (nên {lo}–{hi} giây)</small></div>
      <div className={`sp-metric ${wpmCls}`}><b>{m.wpm}</b><small>từ / phút (tự nhiên 120–170)</small></div>
      <div className={`sp-metric ${m.pausesLong ? 'lo' : m.pausesMid > 3 ? 'mid' : 'hi'}`}><b>{m.pausesMid + m.pausesLong}</b><small>chỗ ngắt{m.pausesLong ? ` (${m.pausesLong} chỗ ≥ 2 giây)` : ''}</small></div>
      <div className={`sp-metric ${m.fillersPer100 > 6 ? 'lo' : m.fillersPer100 > 3 ? 'mid' : 'hi'}`}><b>{m.fillers}</b><small>lần um / uh</small></div>
      {why?.length > 0 && <div className="sp-why">Trôi chảy bị trừ vì: {why.join('; ')}.</div>}
    </div>
  )
}

export default function AnswerResult({ setId, answer, compact = false }) {
  const r = answer.result
  const m = answer.metrics
  const [open, setOpen] = useState(!compact)
  if (!r) return null
  return (
    <div className="sp-result">
      <div className="sp-result-head">
        <BandChip band={r.band} />
        <CriteriaRow criteria={r.criteria} />
      </div>
      {r.relevance !== 'ok' && (
        <div className="sp-warn">{r.relevance === 'off' ? 'Câu trả lời lạc đề — chưa trả lời đúng câu hỏi.' : 'Câu trả lời mới đúng một phần câu hỏi.'}</div>
      )}
      <div className="sp-row">
        <AudioButton load={() => ss.fetchAnswerAudio(setId, answer.id)} label="Nghe lại giọng mình" />
        {compact && <button className="wr-link-btn" onClick={() => setOpen(o => !o)}>{open ? 'Thu gọn' : 'Xem chi tiết'}</button>}
      </div>
      {open && (
        <>
          <h4>Bạn đã nói <small>(máy chuyển giọng nói thành chữ)</small></h4>
          <Transcript tokens={m.tokens || []} />
          <div className="sp-legend"><span className="sp-filler">um</span> ngập ngừng <span className="sp-repeat">lặp</span> lặp từ
            <span className="sp-unclear">từ</span> máy nghe không rõ <span className="sp-pause">⏸</span> khoảng ngắt</div>
          <Metrics m={m} why={r.parts?.fluencyWhy} />

          {r.errors?.length > 0 && (
            <>
              <h4>Lỗi cần sửa</h4>
              <ul className="sp-errors">
                {r.errors.map((e, i) => (
                  <li key={i}><span className="sp-bad">{e.quote}</span> → <span className="sp-good">{e.fix}</span>{e.why && <small>{e.why}</small>}</li>
                ))}
              </ul>
            </>
          )}
          {(r.good?.length > 0 || r.tips?.length > 0) && (
            <div className="sp-two">
              {r.good?.length > 0 && <div><h4>Làm tốt</h4><ul>{r.good.map((x, i) => <li key={i}>{x}</li>)}</ul></div>}
              {r.tips?.length > 0 && <div><h4>Lần sau thử</h4><ul>{r.tips.map((x, i) => <li key={i}>{x}</li>)}</ul></div>}
            </div>
          )}
          {r.improved && (
            <div className="sp-sample">
              <h4>Câu của bạn, nâng cấp <small>giữ ý của bạn, sửa lỗi và diễn đạt hay hơn</small></h4>
              <p>{r.improved}</p>
            </div>
          )}
          {r.model && (
            <div className="sp-sample sp-sample--model">
              <h4>Câu trả lời mẫu band 8 <AudioButton load={() => ss.fetchModelAudio(setId, answer.id)} label="Nghe mẫu" /></h4>
              <p>{r.model}</p>
            </div>
          )}
          <p className="sp-note">Phát âm và độ trôi chảy được <b>ước lượng</b> từ tốc độ nói, khoảng ngắt và độ rõ khi máy nghe —
            không chấm được ngữ điệu, trọng âm. Từ vựng, ngữ pháp và độ mạch lạc do AI chấm theo tiêu chí IELTS.</p>
        </>
      )}
    </div>
  )
}
