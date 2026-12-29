import { useEffect, useRef, useState } from 'react'
import * as ss from '../../store/speakingStore.js'
import { BandChip } from '../IeltsGrade.jsx'
import { blockReload } from '../../realtime/reloadGuard.js'
import Recorder, { fmtSec } from './Recorder.jsx'
import { AudioButton, Metrics, Transcript } from './AnswerResult.jsx'
import { PrepTimer, QuestionAudio } from './Shared.jsx'

// Luyện phản xạ & tốc độ nói (speaking_reflex.py):
//  quick     — giám khảo hỏi liên tục, nghe xong tự ghi âm 20 giây, sang câu ngay; chấm cả lượt lúc kết thúc
//  translate — hiện 1 ý tiếng Việt, nói ngay bằng tiếng Anh (12 giây); kết thúc lượt AI so nghĩa, sửa câu
//  minute    — nói 1 phút không dừng về 1 chủ đề, chấm ngay từng lần, nói lại được
//  pace      — đọc to 1 đoạn văn, đo từ/phút so với tốc độ mục tiêu, từ đọc sót, chỗ ngập ngừng

export const REFLEX_MODES = {
  quick: { title: 'Hỏi nhanh – đáp ngay', short: 'Hỏi nhanh' },
  minute: { title: 'Nói 1 phút không dừng', short: 'Nói 1 phút' },
  translate: { title: 'Diễn đạt Việt → Anh', short: 'Việt → Anh' },
  pace: { title: 'Đọc to bấm tốc độ', short: 'Tốc độ nói' },
}

const byTime = list => [...list].sort((a, b) => (a.createdAt || '').localeCompare(b.createdAt || '') || a.id - b.id)
function latestBy(answers) {
  const out = {}
  byTime(answers).forEach(a => { if (a.result) out[a.qId] = a })
  return out
}
const latCls = s => s == null ? '' : s <= 2 ? 'hi' : s <= 4 ? 'mid' : 'lo'
const fmtLat = s => s == null ? '—' : `${s.toFixed(1)}s`

export default function Reflex({ set, onChange }) {
  const mode = set.data.mode
  if (mode === 'minute') return <Minute set={set} onChange={onChange} />
  if (mode === 'pace') return <Pace set={set} onChange={onChange} />
  return <RapidRound set={set} onChange={onChange} />
}

// ─── quick + translate: một lượt liên tục, chấm ngầm, tổng kết cuối lượt ─────

function RapidRound({ set, onChange }) {
  const mode = set.data.mode
  const qs = set.data.questions
  const [phase, setPhase] = useState(set.result ? 'result' : 'intro')
  const [idx, setIdx] = useState(0)
  const [step, setStep] = useState(mode === 'quick' ? 'listen' : 'rec')
  const [showText, setShowText] = useState(false)
  const [jobs, setJobs] = useState({})                    // qId → { status: up|ok|fail, error }
  const [round, setRound] = useState(0)                   // mỗi lượt làm lại → bộ job mới
  const [finishing, setFinishing] = useState(false)
  const [error, setError] = useState('')
  const changed = useRef(onChange)
  changed.current = onChange

  useEffect(() => (phase === 'run' || phase === 'wrap' ? blockReload('speaking-reflex') : undefined), [phase])

  const q = qs[idx]
  const startQ = i => { setIdx(i); setStep(mode === 'quick' ? 'listen' : 'rec'); setShowText(false) }
  const begin = () => { setJobs({}); setRound(r => r + 1); setPhase('run'); startQ(0) }

  const upload = (qId, blob, silences) => {
    setJobs(j => ({ ...j, [qId]: { status: 'up' } }))
    ss.submitAnswer(set.id, qId, blob, silences)
      .then(() => { setJobs(j => ({ ...j, [qId]: { status: 'ok' } })); changed.current() })
      .catch(e => setJobs(j => ({ ...j, [qId]: { status: 'fail', error: e.message } })))
  }
  const next = () => (idx + 1 >= qs.length ? setPhase('wrap') : startQ(idx + 1))
  const recorded = (blob, silences) => { upload(q.id, blob, silences); next() }

  const pending = Object.values(jobs).filter(j => j.status === 'up').length
  const failed = qs.filter(x => jobs[x.id]?.status === 'fail')
  const okCount = Object.values(jobs).filter(j => j.status === 'ok').length

  const finish = async () => {
    setFinishing(true); setError('')
    try { await ss.finishTest(set.id); await onChange(); setPhase('result') } catch (e) { setError(e.message) } finally { setFinishing(false) }
  }

  if (phase === 'result' && set.result) return <RoundResult set={set} onAgain={begin} />

  if (phase === 'intro') {
    return (
      <section className="sp-qcard sp-intro">
        <h2>{REFLEX_MODES[mode].title}</h2>
        {mode === 'quick' ? (
          <ul>
            <li>{qs.length} câu hỏi Part 1 liên tiếp, không hiện chữ — phải <b>nghe và hiểu ngay</b>.</li>
            <li>Giám khảo hỏi xong, máy <b>tự ghi âm</b>; mỗi câu tối đa {qs[0].limit} giây. Bấm <b>Xong</b> để sang câu tiếp.</li>
            <li>Mục tiêu: mở miệng trong <b>2 giây</b>, trả lời thẳng + 1 lý do / ví dụ.</li>
          </ul>
        ) : (
          <ul>
            <li>{qs.length} ý bằng tiếng Việt hiện lần lượt. Đọc xong <b>nói ngay bằng tiếng Anh</b> — máy ghi âm từ lúc câu hiện ra.</li>
            <li>Mỗi câu tối đa {qs[0].limit} giây. Không cần dịch từng chữ, nói tự nhiên như khi thi.</li>
            <li>Hết lượt AI so nghĩa, sửa câu và cho 2 cách nói mẫu.</li>
          </ul>
        )}
        <p>Thời gian phản xạ = từ lúc bắt đầu ghi âm đến khi bạn nói từ có nghĩa đầu tiên (um/uh không tính). Nên đeo tai nghe.</p>
        <button className="wr-btn wr-btn--primary" onClick={begin}>Bắt đầu</button>
      </section>
    )
  }

  if (phase === 'wrap') {
    return (
      <section className="sp-qcard">
        <h2>Hết lượt</h2>
        {pending > 0 && <div className="sp-grading"><span className="wr-spinner" /> Đang xử lý nốt {pending} câu…</div>}
        {failed.map(x => (
          <div key={x.id} className="sp-retry">
            <div><b>Câu {qs.indexOf(x) + 1}</b> · {x.text} <div className="wr-error">{jobs[x.id].error}</div></div>
            <Recorder limit={x.limit} label="Nói lại câu này" onDone={(b, s) => upload(x.id, b, s)} />
          </div>
        ))}
        {error && <div className="wr-error">{error}</div>}
        <button className="wr-btn wr-btn--primary" disabled={pending > 0 || finishing || okCount === 0} onClick={finish}>
          {finishing ? <><span className="wr-spinner" /> AI đang nhận xét cả lượt…</> : 'Xem kết quả'}
        </button>
      </section>
    )
  }

  // phase run
  return (
    <section className="sp-qcard sp-live">
      <div className="sp-progress"><span style={{ width: `${(idx / qs.length) * 100}%` }} /></div>
      <div className="sp-qmeta">
        Câu {idx + 1}/{qs.length}{q.topic ? ` · ${q.topic}` : ''}
        {pending > 0 && <span className="sp-bg-grade"><span className="wr-spinner" /> đang xử lý ngầm {pending} câu</span>}
      </div>
      {mode === 'translate' ? (
        <>
          <h2 className="sp-qtext sp-vi">{q.text}</h2>
          <small className="wr-muted-sm">Nói bằng tiếng Anh ngay bây giờ…</small>
        </>
      ) : (
        <>
          {showText ? <h2 className="sp-qtext">{q.text}</h2>
            : <button className="wr-link-btn" onClick={() => setShowText(true)}>Hiện câu hỏi</button>}
          <QuestionAudio key={`${round}-${q.id}`} setId={set.id} qId={q.id} autoPlay
            onEnded={() => setStep(s => (s === 'listen' ? 'rec' : s))} />
          {step === 'listen' && <button className="wr-link-btn" onClick={() => setStep('rec')}>Trả lời ngay</button>}
        </>
      )}
      {step === 'rec' && <Recorder key={`${round}-${q.id}`} limit={q.limit} autoStart onDone={recorded} />}
      <div className="sp-row sp-row--end">
        <button className="wr-link-btn" onClick={next}>Bỏ qua câu này</button>
      </div>
    </section>
  )
}

function RoundResult({ set, onAgain }) {
  const r = set.result
  const st = r.stats || {}
  const mode = set.data.mode
  const last = latestBy(set.answers)
  return (
    <>
      <section className="sp-qcard sp-overall">
        <div className="sp-stats">
          <div className={`sp-metric ${latCls(st.avgLatency)}`}><b>{fmtLat(st.avgLatency)}</b><small>phản xạ trung bình (tốt ≤ 2 giây)</small></div>
          <div className="sp-metric"><b>{st.fast}/{st.answered}</b><small>câu mở lời trong 2 giây</small></div>
          {mode === 'translate'
            ? <div className={`sp-metric ${st.correct === st.answered ? 'hi' : st.correct >= st.answered / 2 ? 'mid' : 'lo'}`}><b>{st.correct}/{st.answered}</b><small>câu đúng nghĩa</small></div>
            : <div className={`sp-metric ${st.relevant === st.answered ? 'hi' : st.relevant >= st.answered / 2 ? 'mid' : 'lo'}`}><b>{st.relevant}/{st.answered}</b><small>câu trả lời đúng ý</small></div>}
          {st.avgWpm != null && <div className="sp-metric"><b>{st.avgWpm}</b><small>từ / phút</small></div>}
          {st.fluency != null && <div className="sp-metric sp-metric--band"><BandChip band={st.fluency} size="sm" /><small>trôi chảy (ước lượng)</small></div>}
        </div>
        {st.answered < st.total && <p className="wr-muted-sm">{st.total - st.answered} câu bỏ qua, không tính.</p>}
        {r.summary && <p>{r.summary}</p>}
        {r.tips?.length > 0 && <div><h4>Lần sau thử</h4><ul>{r.tips.map((x, i) => <li key={i}>{x}</li>)}</ul></div>}
        <button className="wr-btn wr-btn--primary" onClick={onAgain}>Làm lại lượt này</button>
      </section>
      <section className="sp-review">
        {set.data.questions.map((q, i) => {
          const a = last[q.id]
          const it = r.items?.[String(q.id)]
          return (
            <div key={q.id} className="sp-rx-item">
              <div className="sp-rx-head">
                <span className="sp-review-n">{i + 1}</span>
                <span className="sp-review-q">{mode === 'translate' && <small>Ý cần nói</small>}{q.text}</span>
                {a && <span className={`sp-lat ${latCls(a.metrics?.latency)}`} title="Thời gian phản xạ">⏱ {fmtLat(a.metrics?.latency)}</span>}
                {it && mode === 'translate' && <span className={`sp-verdict ${it.meaning}`}>{{ ok: 'Đúng nghĩa', partial: 'Thiếu ý', wrong: 'Sai nghĩa' }[it.meaning]}</span>}
                {it && mode === 'quick' && <span className={`sp-verdict ${it.relevant ? 'ok' : 'wrong'}`}>{it.relevant ? 'Đúng ý' : 'Chưa đúng ý'}</span>}
              </div>
              {!a ? <p className="wr-muted-sm">Bỏ qua.</p> : (
                <div className="sp-rx-body">
                  <div className="sp-row">
                    <span className="sp-said"><small>Bạn nói</small>{a.transcript || '—'}</span>
                    <AudioButton load={() => ss.fetchAnswerAudio(set.id, a.id)} label="Nghe lại" />
                  </div>
                  {it?.fix && mode === 'translate' && it.fix.toLowerCase() !== (a.transcript || '').toLowerCase() &&
                    <div className="sp-fix"><small>Sửa</small><span className="sp-good">{it.fix}</span></div>}
                  {it?.better && <div className="sp-fix"><small>Hay hơn</small><span className="sp-good">{it.better}</span></div>}
                  {mode === 'translate' && q.models?.length > 0 && (
                    <div className="sp-fix"><small>Cách nói mẫu</small><span>{q.models.join('  ·  ')}</span></div>
                  )}
                  {q.focus && <div className="sp-fix"><small>Mẫu câu</small><span>{q.focus}</span></div>}
                  {it?.note && <p className="sp-note-sm">{it.note}</p>}
                </div>
              )}
            </div>
          )
        })}
      </section>
    </>
  )
}

// ─── minute: nói 1 phút không dừng ───────────────────────────────────────────

function Minute({ set, onChange }) {
  const qs = set.data.questions
  const [idx, setIdx] = useState(0)
  const [step, setStep] = useState('ready')          // ready | prep | rec | grading
  const [notes, setNotes] = useState('')
  const [error, setError] = useState('')
  const [shown, setShown] = useState(null)           // id lần nói đang xem
  const q = qs[idx]
  const tries = byTime(set.answers.filter(a => a.qId === q.id && a.result))
  const cur = tries.find(a => a.id === shown) || tries[tries.length - 1]

  useEffect(() => (step === 'prep' || step === 'rec' || step === 'grading' ? blockReload('speaking-minute') : undefined), [step])

  const go = i => { setIdx(i); setStep('ready'); setNotes(''); setError(''); setShown(null) }
  const recorded = async (blob, silences) => {
    setStep('grading'); setError('')
    try {
      const a = await ss.submitAnswer(set.id, q.id, blob, silences)
      await onChange()
      setShown(a.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setStep('ready')
    }
  }

  return (
    <>
      <div className="sp-tabs">
        {qs.map((x, i) => {
          const n = set.answers.filter(a => a.qId === x.id && a.result).length
          return (
            <button key={x.id} className={`sp-tab${i === idx ? ' on' : ''}`} disabled={step !== 'ready'} onClick={() => go(i)}>
              Chủ đề {i + 1}{n > 0 && <small> · {n} lần</small>}
            </button>
          )
        })}
      </div>
      <section className="sp-qcard sp-live">
        <h2 className="sp-qtext">{q.text}</h2>
        {q.hints?.length > 0 && (
          <div className="sp-hints"><small>Gợi ý ý:</small>{q.hints.map((h, i) => <span key={i}>{h}</span>)}</div>
        )}
        <QuestionAudio key={q.id} setId={set.id} qId={q.id} compact label="Nghe đề" playingLabel="Đang đọc đề…" />
        {step === 'ready' && (
          <div className="sp-row">
            <button className="sp-btn sp-btn--rec" onClick={() => setStep('prep')}>{tries.length ? 'Nói lại' : 'Bắt đầu'} (10 giây chuẩn bị)</button>
            <button className="wr-link-btn" onClick={() => setStep('rec')}>Nói luôn, không chuẩn bị</button>
          </div>
        )}
        {step === 'prep' && <PrepTimer seconds={10} notes={notes} setNotes={setNotes} onDone={() => setStep('rec')} />}
        {step === 'rec' && (
          <>
            {notes && <div className="sp-notes-view">Ghi chú: {notes}</div>}
            <p className="wr-muted-sm">Nói liên tục đến hết 60 giây — bí ý thì kể ví dụ, so sánh với trước đây, nói cảm nghĩ của bạn.</p>
            <Recorder key={`${q.id}-${tries.length}`} limit={60} minHint={60} autoStart onDone={recorded} />
          </>
        )}
        {step === 'grading' && <div className="sp-grading"><span className="wr-spinner" /> Đang nghe và chấm… (~15 giây)</div>}
        {error && <div className="wr-error">{error}</div>}
        {step === 'ready' && idx + 1 < qs.length && tries.length > 0 &&
          <div className="sp-row sp-row--end"><button className="wr-btn" onClick={() => go(idx + 1)}>Chủ đề tiếp →</button></div>}
      </section>

      {tries.length > 1 && (
        <div className="sp-tries">
          {tries.map((a, i) => {
            const prev = tries[i - 1]?.result?.band
            const d = prev != null ? a.result.band - prev : 0
            return (
              <button key={a.id} className={`sp-attempt${cur?.id === a.id ? ' on' : ''}`} onClick={() => setShown(a.id)}>
                <small>Lần {i + 1}</small><BandChip band={a.result.band} size="sm" />
                <small>{fmtSec(a.metrics.speech)}</small>
                {d !== 0 && <span className={d > 0 ? 'sp-up' : 'sp-down'}>{d > 0 ? '▲' : '▼'}{Math.abs(d)}</span>}
              </button>
            )
          })}
        </div>
      )}
      {cur && <MinuteResult setId={set.id} answer={cur} />}
    </>
  )
}

function MinuteResult({ setId, answer }) {
  const r = answer.result
  const m = answer.metrics
  const pct = Math.min(100, (m.speech / 60) * 100)
  return (
    <section className="sp-qcard sp-result">
      <div className="sp-result-head">
        <BandChip band={r.band} />
        <div className="sp-keep">
          <div><b>Giữ được {fmtSec(m.speech)}</b> / 1:00 <small>thời gian thực sự nói</small></div>
          <div className="sp-keep-bar"><span className={m.speech >= 50 ? 'hi' : m.speech >= 35 ? 'mid' : 'lo'} style={{ width: `${pct}%` }} /></div>
        </div>
      </div>
      {r.onTopic === false && <div className="sp-warn">Bài nói lạc đề — điểm bị giới hạn ở 5.0.</div>}
      {r.comment && <p>{r.comment}</p>}
      <div className="sp-row"><AudioButton load={() => ss.fetchAnswerAudio(setId, answer.id)} label="Nghe lại giọng mình" /></div>
      <h4>Bạn đã nói <small>(máy chuyển giọng nói thành chữ)</small></h4>
      <Transcript tokens={m.tokens || []} />
      <Metrics m={m} why={r.fluencyWhy} />
      {r.extend?.length > 0 && (
        <>
          <h4>Cách kéo dài bài nói</h4>
          <ul className="sp-extend">{r.extend.map((x, i) => <li key={i}>{x}</li>)}</ul>
        </>
      )}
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
      {r.model && (
        <div className="sp-sample sp-sample--model">
          <h4>Bài của bạn, nói trôi chảy band 7.5 <AudioButton load={() => ss.fetchModelAudio(setId, answer.id)} label="Nghe mẫu" /></h4>
          <p>{r.model}</p>
        </div>
      )}
      <p className="sp-note">Điểm ở đây là <b>độ trôi chảy ước lượng</b> (tốc độ, chỗ ngắt, um/uh, có nói đủ 1 phút không) — không phải band Speaking đầy đủ.</p>
    </section>
  )
}

// ─── pace: đọc to, đo tốc độ ─────────────────────────────────────────────────

const VERDICT = {
  ok: ['Đúng tốc độ', 'hi'],
  slow: ['Chậm hơn mục tiêu', 'mid'],
  fast: ['Nhanh hơn mục tiêu', 'mid'],
}

function Pace({ set, onChange }) {
  const q = set.data.questions[0]
  const target = set.data.targetWpm
  const words = q.text.match(/\S+/g) || []
  const [step, setStep] = useState('ready')            // ready | rec | grading
  const [pacer, setPacer] = useState(() => localStorage.getItem('speaking_pacer') !== '0')
  const [lit, setLit] = useState(-1)                   // từ đang tô theo tốc độ mục tiêu
  const [error, setError] = useState('')
  const [shown, setShown] = useState(null)
  const t0 = useRef(0)
  const tries = byTime(set.answers.filter(a => a.result?.pace))
  const cur = tries.find(a => a.id === shown) || tries[tries.length - 1]

  useEffect(() => (step !== 'ready' ? blockReload('speaking-pace') : undefined), [step])
  useEffect(() => {
    if (step !== 'rec' || !pacer || !t0.current) return undefined
    const id = setInterval(() => setLit(Math.floor(((Date.now() - t0.current) / 60000) * target)), 100)
    return () => clearInterval(id)
  }, [step, pacer, target])

  const started = () => { t0.current = Date.now(); setLit(0); setStep('rec') }
  const recorded = async (blob, silences) => {
    setStep('grading'); setLit(-1); t0.current = 0; setError('')
    try {
      const a = await ss.submitAnswer(set.id, q.id, blob, silences)
      await onChange()
      setShown(a.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setStep('ready')
    }
  }
  const p = cur?.result?.pace
  const view = step === 'ready' && p ? p.status : null

  return (
    <>
      <section className="sp-qcard sp-live">
        <div className="sp-qmeta">
          Mục tiêu <b className="sp-target">{target} từ/phút</b> · {words.length} từ · khoảng {fmtSec((words.length / target) * 60)}
        </div>
        <p className={`sp-passage${step === 'rec' && pacer ? ' pacing' : ''}`}>
          {words.map((w, i) => {
            const st = view?.[i]
            const cls = st === 'miss' ? 'miss' : st === 'pause' ? 'pause' : step === 'rec' && pacer && i < lit ? 'read' : step === 'rec' && pacer && i === lit ? 'now' : ''
            return <span key={i}>{st === 'pause' && <span className="sp-pause" title="Ngập ngừng giữa câu">⏸</span>}<span className={cls || undefined}>{w}</span>{' '}</span>
          })}
        </p>
        {view && <div className="sp-legend"><span className="miss-l">từ</span> đọc sót / sai <span className="sp-pause">⏸</span> ngập ngừng giữa câu (≥ 0.6 giây, không phải chỗ có dấu câu)</div>}
        <div className="sp-row">
          <QuestionAudio setId={set.id} qId={q.id} compact label={`Nghe mẫu ${q.modelWpm || target} từ/phút`} playingLabel="Đang đọc mẫu…" />
          <label className="sp-check">
            <input type="checkbox" checked={pacer} disabled={step !== 'ready'}
              onChange={e => { setPacer(e.target.checked); localStorage.setItem('speaking_pacer', e.target.checked ? '1' : '0') }} />
            Tô chữ chạy theo tốc độ mục tiêu khi đọc
          </label>
        </div>
        {step !== 'grading' && (
          <Recorder key={`r${tries.length}`} limit={q.limit} label={tries.length ? 'Đọc lại' : 'Bắt đầu đọc'} onStart={started} onDone={recorded} />
        )}
        {step === 'grading' && <div className="sp-grading"><span className="wr-spinner" /> Đang nghe và đo tốc độ…</div>}
        {error && <div className="wr-error">{error}</div>}
      </section>
      {p && step === 'ready' && <PaceResult setId={set.id} answer={cur} tries={tries} onPick={setShown} />}
    </>
  )
}

function PaceResult({ setId, answer, tries, onPick }) {
  const p = answer.result.pace
  const [label, cls] = VERDICT[p.verdict] || VERDICT.ok
  const lo = Math.round(p.target * 0.9), hi = Math.round(p.target * 1.1)
  const max = Math.max(220, p.wpm + 20)
  return (
    <section className="sp-qcard sp-result">
      <div className="sp-pace-head">
        <div className={`sp-pace-wpm ${cls}`}><b>{p.wpm}</b><small>từ / phút</small></div>
        <div className="sp-pace-meter">
          <div className="sp-pace-scale">
            <span className="band" style={{ left: `${(lo / max) * 100}%`, width: `${((hi - lo) / max) * 100}%` }} />
            <span className="you" style={{ left: `${Math.min(100, (p.wpm / max) * 100)}%` }} />
          </div>
          <div className="sp-pace-cap"><b className={cls}>{label}</b> · vùng mục tiêu {lo}–{hi} từ/phút</div>
        </div>
      </div>
      <div className="sp-metrics">
        <div className={`sp-metric ${p.accuracy >= 95 ? 'hi' : p.accuracy >= 85 ? 'mid' : 'lo'}`}><b>{p.accuracy}%</b><small>đọc đúng từ</small></div>
        <div className={`sp-metric ${p.missed === 0 ? 'hi' : p.missed <= 4 ? 'mid' : 'lo'}`}><b>{p.missed}</b><small>từ sót / sai</small></div>
        <div className={`sp-metric ${p.hesitations === 0 ? 'hi' : p.hesitations <= 3 ? 'mid' : 'lo'}`}><b>{p.hesitations}</b><small>chỗ ngập ngừng</small></div>
        <div className="sp-metric"><b>{fmtSec(p.seconds)}</b><small>thời gian đọc</small></div>
      </div>
      <div className="sp-row">
        <AudioButton load={() => ss.fetchAnswerAudio(setId, answer.id)} label="Nghe lại giọng mình" />
      </div>
      {tries.length > 1 && (
        <>
          <h4>Các lần đọc</h4>
          <div className="sp-tries">
            {tries.map((a, i) => {
              const x = a.result.pace
              const prevGap = i > 0 ? Math.abs(tries[i - 1].result.pace.wpm - x.target) : null
              const better = prevGap != null && Math.abs(x.wpm - x.target) < prevGap
              return (
                <button key={a.id} className={`sp-attempt${a.id === answer.id ? ' on' : ''}`} onClick={() => onPick(a.id)}>
                  <small>Lần {i + 1}</small><b>{x.wpm}</b><small>{x.accuracy}% · {x.hesitations} ⏸</small>
                  {prevGap != null && <span className={better ? 'sp-up' : 'sp-down'}>{better ? '▲ gần mục tiêu hơn' : '▼'}</span>}
                </button>
              )
            })}
          </div>
        </>
      )}
      <p className="sp-note">
        {p.verdict === 'slow' ? 'Đọc chậm: nối các từ chức năng (of the, in a, to be) và đọc theo cụm 3–5 từ thay vì từng từ.'
          : p.verdict === 'fast' ? 'Đọc nhanh: dừng ngắn ở dấu phẩy, dấu chấm; nhấn rõ từ khoá để người nghe kịp hiểu.'
            : 'Tốc độ tốt. Tăng mục tiêu lên một mức hoặc đọc lại không nhìn chữ tô để luyện giữ nhịp.'}
        {' '}Tốc độ tự nhiên trong IELTS Speaking khoảng 120–170 từ/phút. Chỉ tính từ lúc nói từ đầu đến từ cuối, bỏ um/uh.
      </p>
    </section>
  )
}
