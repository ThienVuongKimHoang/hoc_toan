import { useEffect, useState } from 'react'
import * as ss from '../../store/speakingStore.js'
import { BandChip } from '../IeltsGrade.jsx'
import Recorder from './Recorder.jsx'
import AnswerResult from './AnswerResult.jsx'
import { CueCard, KIND_LABEL, PrepTimer, QuestionAudio } from './Shared.jsx'

// Luyện lẻ: mỗi câu hỏi nghe → nói → xem chấm → nói lại bao nhiêu lần tuỳ ý; các lần nói xếp cạnh nhau để so.

export default function Drill({ set, onChange }) {
  const qs = set.data.questions
  const [idx, setIdx] = useState(() => Math.max(0, qs.findIndex(q => !set.answers.some(a => a.qId === q.id))))
  const q = qs[idx]
  const mine = set.answers.filter(a => a.qId === q.id && a.result)
  const [shown, setShown] = useState(null)          // id lần nói đang xem
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [prep, setPrep] = useState(false)
  const [notes, setNotes] = useState('')
  const [recKey, setRecKey] = useState(0)
  const [autoRec, setAutoRec] = useState(false)

  useEffect(() => { setShown(null); setPrep(false); setNotes(''); setError(''); setAutoRec(false) }, [q.id])
  const current = mine.find(a => a.id === shown) || mine.at(-1)

  const submit = async (blob, silences) => {
    setBusy(true); setError(''); setAutoRec(false)
    try {
      const a = await ss.submitAnswer(set.id, q.id, blob, silences)
      await onChange()
      setShown(a.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false); setRecKey(k => k + 1)
    }
  }

  return (
    <div className="sp-drill">
      <nav className="sp-qnav">
        {qs.map((x, i) => {
          const best = set.answers.filter(a => a.qId === x.id && a.result).at(-1)
          return (
            <button key={x.id} className={`sp-qdot${i === idx ? ' on' : ''}${best ? ' done' : ''}`} onClick={() => setIdx(i)} disabled={busy}>
              {i + 1}{best && <small>{best.result.band.toFixed(1)}</small>}
            </button>
          )
        })}
      </nav>

      <section className="sp-qcard">
        <div className="sp-qmeta">{KIND_LABEL[q.kind]}{q.topic ? ` · ${q.topic}` : ''} · nói tối đa {q.limit}s</div>
        {q.cue ? <CueCard cue={q.cue} /> : <h2 className="sp-qtext">{q.text}</h2>}
        <QuestionAudio setId={set.id} qId={q.id} />

        {q.kind === 'p2' && prep && <PrepTimer notes={notes} setNotes={setNotes} onDone={() => { setPrep(false); setAutoRec(true); setRecKey(k => k + 1) }} />}
        {q.kind === 'p2' && !prep && notes && <div className="sp-notes-view">Ghi chú: {notes}</div>}

        {busy ? (
          <div className="sp-grading"><span className="wr-spinner" /> Đang nghe và chấm câu trả lời… (10–20 giây)</div>
        ) : !prep && (
          <div className="sp-row">
            <Recorder key={recKey} limit={q.limit} autoStart={autoRec} minHint={q.kind === 'p2' ? 60 : 0}
              label={mine.length ? 'Nói lại' : 'Bắt đầu nói'} onDone={submit} />
            {q.kind === 'p2' && <button className="wr-btn wr-btn--ghost" onClick={() => setPrep(true)}>Chuẩn bị 1 phút</button>}
          </div>
        )}
        {error && <div className="wr-error">{error}</div>}
      </section>

      {mine.length > 0 && (
        <section className="sp-attempts">
          <div className="sp-attempt-tabs">
            {mine.map((a, i) => {
              const prev = mine[i - 1]?.result.band
              const d = prev == null ? 0 : a.result.band - prev
              return (
                <button key={a.id} className={`sp-attempt${current?.id === a.id ? ' on' : ''}`} onClick={() => setShown(a.id)}>
                  Lần {i + 1} <BandChip band={a.result.band} size="sm" />
                  {d !== 0 && <small className={d > 0 ? 'up' : 'down'}>{d > 0 ? '▲' : '▼'} {Math.abs(d).toFixed(1)}</small>}
                </button>
              )
            })}
          </div>
          {current && <AnswerResult key={current.id} setId={set.id} answer={current} />}
        </section>
      )}

      <div className="sp-row sp-row--end">
        {idx > 0 && <button className="wr-btn wr-btn--ghost" disabled={busy} onClick={() => setIdx(idx - 1)}>← Câu trước</button>}
        {idx < qs.length - 1 && <button className="wr-btn wr-btn--primary" disabled={busy} onClick={() => setIdx(idx + 1)}>Câu tiếp →</button>}
      </div>
    </div>
  )
}
