import { useEffect, useRef, useState } from 'react'
import * as ss from '../../store/speakingStore.js'
import { BandChip } from '../IeltsGrade.jsx'
import { blockReload } from '../../realtime/reloadGuard.js'
import Recorder from './Recorder.jsx'
import AnswerResult, { CriteriaRow } from './AnswerResult.jsx'
import { CueCard, KIND_LABEL, PrepTimer, QuestionAudio } from './Shared.jsx'

// Thi thử như thật: giám khảo đọc câu hỏi (chữ ẩn, bấm mới hiện) → nghe xong tự bắt đầu ghi âm → "Xong" sang câu tiếp.
// Part 2: hiện cue card, 1 phút chuẩn bị có ghi chú, nói tối đa 2 phút. Mỗi câu được gửi đi chấm NGẦM ngay khi
// chuyển câu, nên lúc hết bài phần lớn đã chấm xong. Câu nào máy không nghe được thì nói lại ở màn cuối.

export default function MockTest({ set, onChange }) {
  const qs = set.data.questions
  const answered = new Set(set.answers.filter(a => a.result).map(a => a.qId))
  const firstOpen = qs.findIndex(q => !answered.has(q.id))
  const [phase, setPhase] = useState(set.result ? 'result' : 'intro')
  const [idx, setIdx] = useState(Math.max(0, firstOpen))
  const [step, setStep] = useState('listen')         // listen | prep | rec
  const [showText, setShowText] = useState(false)
  const [notes, setNotes] = useState('')
  const [jobs, setJobs] = useState({})               // qId → { status: up|ok|fail, error }
  const [finishing, setFinishing] = useState(false)
  const [error, setError] = useState('')
  const changed = useRef(onChange)
  changed.current = onChange

  useEffect(() => (phase === 'q' || phase === 'grading' ? blockReload('speaking-test') : undefined), [phase])

  const q = qs[idx]
  const startQ = i => { setIdx(i); setStep('listen'); setShowText(false) }

  const upload = (qId, blob, silences) => {
    setJobs(j => ({ ...j, [qId]: { status: 'up' } }))
    ss.submitAnswer(set.id, qId, blob, silences)
      .then(() => { setJobs(j => ({ ...j, [qId]: { status: 'ok' } })); changed.current() })
      .catch(e => setJobs(j => ({ ...j, [qId]: { status: 'fail', error: e.message } })))
  }
  const next = () => {
    const n = qs.findIndex((x, i) => i > idx && !answered.has(x.id))
    if (n === -1) setPhase('grading')
    else startQ(n)
  }
  const recorded = (blob, silences) => { upload(q.id, blob, silences); next() }

  const pending = Object.values(jobs).filter(j => j.status === 'up').length
  const failed = qs.filter(x => jobs[x.id]?.status === 'fail' && !answered.has(x.id))
  const skipped = qs.filter(x => !answered.has(x.id) && !jobs[x.id])

  const finish = async () => {
    setFinishing(true); setError('')
    try { await ss.finishTest(set.id); await onChange(); setPhase('result') } catch (e) { setError(e.message) } finally { setFinishing(false) }
  }

  if (phase === 'result' && set.result) return <TestResult set={set} />

  if (phase === 'intro') {
    const resume = answered.size > 0
    return (
      <section className="sp-qcard sp-intro">
        <h2>Thi thử IELTS Speaking</h2>
        <ul>
          <li><b>Part 1</b> · {qs.filter(x => x.kind === 'p1').length} câu hỏi ngắn về bản thân (mỗi câu nói khoảng 20–40 giây)</li>
          <li><b>Part 2</b> · 1 cue card: 1 phút chuẩn bị, nói 1–2 phút</li>
          <li><b>Part 3</b> · {qs.filter(x => x.kind === 'p3').length} câu thảo luận, trả lời có lý do và ví dụ</li>
        </ul>
        <p>Giám khảo đọc câu hỏi, nghe xong máy <b>tự bắt đầu ghi âm</b>. Nói xong bấm <b>Xong</b> để sang câu tiếp.
          Câu hỏi không hiện chữ như khi thi thật — cần thì bấm "Hiện câu hỏi". Đeo tai nghe để tiếng giám khảo không lọt vào micro.</p>
        <button className="wr-btn wr-btn--primary" onClick={() => { setPhase('q'); startQ(Math.max(0, firstOpen)) }}>
          {resume ? `Làm tiếp từ câu ${firstOpen + 1}` : 'Bắt đầu thi'}
        </button>
      </section>
    )
  }

  if (phase === 'grading') {
    return (
      <section className="sp-qcard">
        <h2>Hết bài thi</h2>
        {pending > 0 && <div className="sp-grading"><span className="wr-spinner" /> Đang chấm nốt {pending} câu…</div>}
        {failed.map(x => (
          <div key={x.id} className="sp-retry">
            <div><b>Câu {qs.indexOf(x) + 1}</b> · {x.text} <div className="wr-error">{jobs[x.id].error}</div></div>
            <Recorder limit={x.limit} label="Nói lại câu này" onDone={(b, s) => upload(x.id, b, s)} />
          </div>
        ))}
        {skipped.length > 0 && pending === 0 && <p className="wr-muted-sm">{skipped.length} câu chưa trả lời sẽ không được tính.</p>}
        {error && <div className="wr-error">{error}</div>}
        <button className="wr-btn wr-btn--primary" disabled={pending > 0 || finishing || answered.size === 0} onClick={finish}>
          {finishing ? <><span className="wr-spinner" /> Đang tổng hợp…</> : 'Xem kết quả'}
        </button>
      </section>
    )
  }

  // phase q
  const partStart = idx === 0 || qs[idx - 1].part !== q.part
  return (
    <section className="sp-qcard sp-live">
      <div className="sp-progress"><span style={{ width: `${(idx / qs.length) * 100}%` }} /></div>
      <div className="sp-qmeta">
        {KIND_LABEL[q.kind]} · câu {idx + 1}/{qs.length}
        {pending > 0 && <span className="sp-bg-grade"><span className="wr-spinner" /> đang chấm ngầm {pending} câu</span>}
      </div>
      {partStart && <div className="sp-part-banner">Part {q.part}</div>}
      {q.lead && <p className="sp-lead">{q.lead}</p>}
      {q.cue && step !== 'listen' ? <CueCard cue={q.cue} />
        : showText ? <h2 className="sp-qtext">{q.text}</h2>
          : <button className="wr-link-btn" onClick={() => setShowText(true)}>Hiện câu hỏi</button>}

      <QuestionAudio key={q.id} setId={set.id} qId={q.id} autoPlay
        onEnded={() => setStep(s => s === 'listen' ? (q.kind === 'p2' ? 'prep' : 'rec') : s)} />

      {step === 'listen' && <button className="wr-link-btn" onClick={() => setStep(q.kind === 'p2' ? 'prep' : 'rec')}>Bỏ qua phần đọc, trả lời ngay</button>}
      {step === 'prep' && <PrepTimer notes={notes} setNotes={setNotes} onDone={() => setStep('rec')} />}
      {step === 'rec' && (
        <>
          {q.kind === 'p2' && notes && <div className="sp-notes-view">Ghi chú: {notes}</div>}
          <Recorder key={q.id} limit={q.limit} autoStart minHint={q.kind === 'p2' ? 60 : 0} onDone={recorded} />
        </>
      )}
      <div className="sp-row sp-row--end">
        <button className="wr-link-btn" onClick={next}>Bỏ qua câu này</button>
      </div>
    </section>
  )
}

function TestResult({ set }) {
  const r = set.result
  const qs = set.data.questions
  const first = {}
  set.answers.forEach(a => { if (a.result && !first[a.qId]) first[a.qId] = a })
  const [open, setOpen] = useState(null)
  return (
    <>
      <section className="sp-qcard sp-overall">
        <div className="sp-overall-head">
          <div><small>Band Speaking ước tính</small><BandChip band={r.band} /></div>
          <CriteriaRow criteria={r.criteria} />
        </div>
        {r.summary && <p>{r.summary}</p>}
        <div className="sp-two">
          {r.strengths?.length > 0 && <div><h4>Điểm mạnh</h4><ul>{r.strengths.map((x, i) => <li key={i}>{x}</li>)}</ul></div>}
          {r.priorities?.length > 0 && <div><h4>Ưu tiên luyện</h4><ol>{r.priorities.map((x, i) => <li key={i}>{x}</li>)}</ol></div>}
        </div>
        {r.missing?.length > 0 && <p className="wr-muted-sm">{r.missing.length} câu không trả lời, không tính vào điểm.</p>}
        <p className="sp-note">Band gộp từ lần trả lời đầu của mỗi câu (Part 2 tính gấp đôi). Phát âm là <b>ước lượng</b>.</p>
      </section>
      <section className="sp-review">
        {qs.map((q, i) => {
          const a = first[q.id]
          return (
            <div key={q.id} className={`sp-review-item${open === q.id ? ' open' : ''}`}>
              <button className="sp-review-head" onClick={() => setOpen(open === q.id ? null : q.id)}>
                <span className="sp-review-n">{i + 1}</span>
                <span className="sp-review-q"><small>{KIND_LABEL[q.kind]}</small>{q.text}</span>
                {a ? <BandChip band={a.result.band} size="sm" /> : <small className="wr-muted-sm">bỏ qua</small>}
              </button>
              {open === q.id && (
                <div className="sp-review-body">
                  {q.cue && <CueCard cue={q.cue} />}
                  <QuestionAudio setId={set.id} qId={q.id} compact />
                  {a ? <AnswerResult setId={set.id} answer={a} /> : <p className="wr-muted-sm">Không có câu trả lời.</p>}
                </div>
              )}
            </div>
          )
        })}
      </section>
    </>
  )
}
