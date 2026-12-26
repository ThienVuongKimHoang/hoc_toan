import { useEffect, useMemo, useRef, useState } from 'react'
import ReviewShell from './ReviewShell.jsx'
import VocabSelectPopover from './VocabSelectPopover.jsx'
import * as vocabStore from '../../store/vocabStore.js'
import { IconDocument, IconCheck, IconRefresh, IconEye, IconLoader } from '../VocabIcons.jsx'
import { shuffle } from '../../utils/vocabReview.js'

const MAX_WORDS = 8

// Chọn tối đa 8 từ, ưu tiên từ gặp trong ít đoạn văn nhất → mỗi từ được gặp ở nhiều văn bản khác nhau
export function pickContextWords(words, progress, exclude = new Set()) {
  return shuffle(words.filter(w => !exclude.has(w.id)))
    .sort((a, b) => (progress[a.id]?.contextsSeen || 0) - (progress[b.id]?.contextsSeen || 0))
    .slice(0, MAX_WORDS)
}

function Passage({ segments, render }) {
  // giữ xuống dòng giữa các đoạn
  return (
    <div className="vp-ctx-text" data-vocab-select>
      {segments.map((s, i) => (s.wordId != null ? render(s, i) : <span key={i}>{s.text}</span>))}
    </div>
  )
}

export default function ContextReading({ words, progress, onReview, onDone, onClose, session, contextId }) {
  const [ctx, setCtx] = useState(null)
  const [error, setError] = useState(null)
  const [phase, setPhase] = useState('loading')   // loading → cloze → result (làm trước, đọc sau)
  const [peek, setPeek] = useState(null)          // wordId đang xem nghĩa
  const [showVi, setShowVi] = useState(false)
  const [answers, setAnswers] = useState({})
  const [round, setRound] = useState(0)
  const used = useRef(new Set())
  const jobs = useRef({})   // mỗi lượt chỉ tạo 1 đoạn văn (StrictMode gọi effect 2 lần)
  const byId = useMemo(() => new Map((words || []).map(w => [w.id, w])), [words])

  useEffect(() => {
    let alive = true
    setPhase('loading'); setError(null); setAnswers({}); setShowVi(false); setPeek(null)
    const job = jobs.current[round] || (jobs.current[round] = contextId && round === 0
      ? vocabStore.getContext(contextId)
      : (() => {
          let pick = pickContextWords(words, progress, used.current)
          if (pick.length < 2) { used.current = new Set(); pick = pickContextWords(words, progress) }
          pick.forEach(w => used.current.add(w.id))
          return vocabStore.createContext(pick)
        })())
    job.then(c => { if (alive) { setCtx(c); setPhase('cloze') } })
      .catch(e => { if (alive) { setError(e.message); setPhase('error') } })
    return () => { alive = false }
  }, [round])   // eslint-disable-line react-hooks/exhaustive-deps

  const targets = useMemo(() => (ctx?.segments || []).filter(s => s.wordId != null), [ctx])
  const meta = id => byId.get(id) || ctx?.words?.find(w => w.id === id) || {}
  const bank = useMemo(() => shuffle(targets.map(s => ({ id: s.wordId, word: meta(s.wordId).word || s.text }))), [targets])   // eslint-disable-line react-hooks/exhaustive-deps

  async function check() {
    setPhase('result')
    await Promise.all(targets.map(s => onReview?.(s.wordId, answers[s.wordId] === s.wordId ? 3 : 1, 'context')))
  }

  const nCorrect = targets.filter(s => answers[s.wordId] === s.wordId).length
  const head = ctx && (
    <div className="vp-ctx-head">
      <span className="vp-chip">{ctx.genre}</span>
      <h3>{ctx.title}</h3>
    </div>
  )

  return (
    <ReviewShell icon={<IconDocument size={17} />} title="Gặp lại trong ngữ cảnh" session={session} onClose={onClose} wide>
      {phase === 'loading' && (
        <div className="vp-ctx-loading"><IconLoader size={20} /> AI đang viết một đoạn văn mới chứa các từ bạn đang ôn… (khoảng 15–30 giây)</div>
      )}
      {phase === 'error' && (
        <div className="vp-ctx-loading">
          <p className="wr-error">{error}</p>
          <button className="vp-btn vp-btn--ghost" onClick={() => setRound(r => r + 1)}><IconRefresh size={14} /> Thử lại</button>
        </div>
      )}

      {(phase === 'cloze' || phase === 'result') && ctx && (
        <>
          {head}
          <p className="vp-ctx-guide">{phase === 'cloze'
            ? 'Các từ đang ôn đã được ẩn đi. Đọc đoạn văn và chọn từ phù hợp cho mỗi chỗ trống (chọn dạng gốc của từ).'
            : `Đúng ${nCorrect}/${targets.length} từ. Đọc lại cả đoạn: bấm vào từ để xem nghĩa, bôi đen từ lạ để lưu.`}</p>
          <Passage segments={ctx.segments} render={(s, i) => {
            const pick = answers[s.wordId]
            if (phase === 'result') {
              const ok = pick === s.wordId
              return (
                <span key={i} className="vp-ctx-target-wrap">
                  <button className={`vp-ctx-ans ${ok ? 'ok' : 'bad'}`} onClick={() => setPeek(peek === s.wordId ? null : s.wordId)}>
                    {s.text}{!ok && pick != null && <s> {meta(pick).word}</s>}
                  </button>
                  {peek === s.wordId && <span className="vp-ctx-peek"><b>{meta(s.wordId).word}</b> — {meta(s.wordId).vietnamese}</span>}
                </span>
              )
            }
            return (
              <select key={i} className={`vp-ctx-select${pick != null ? ' is-set' : ''}`} value={pick ?? ''}
                onChange={e => setAnswers(a => ({ ...a, [s.wordId]: e.target.value === '' ? undefined : Number(e.target.value) }))}>
                <option value="">______</option>
                {bank.map(b => <option key={b.id} value={b.id}>{b.word}</option>)}
              </select>
            )
          }} />
          {phase === 'result' && ctx.vietnamese && (
            <div className="vp-ctx-vi">
              <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={() => setShowVi(v => !v)}><IconEye size={13} /> {showVi ? 'Ẩn bản dịch' : 'Xem bản dịch'}</button>
              {showVi && <p>{ctx.vietnamese}</p>}
            </div>
          )}
          <div className="vp-result-actions">
            {phase === 'cloze' ? (
              <>
                <button className="vp-btn vp-btn--primary" onClick={check}
                  disabled={targets.some(s => answers[s.wordId] == null)}><IconCheck size={15} /> Kiểm tra</button>
              </>
            ) : (
              <>
                {words?.length >= 2 && !session && (
                  <button className="vp-btn vp-btn--ghost" onClick={() => setRound(r => r + 1)}><IconRefresh size={14} /> Đọc đoạn khác</button>
                )}
                <button className="vp-btn vp-btn--primary" onClick={() => (onDone ? onDone({ reviewed: targets.length, correct: nCorrect }) : onClose())}>
                  <IconCheck size={15} /> {onDone ? 'Tiếp tục' : 'Xong'}
                </button>
              </>
            )}
          </div>
        </>
      )}
      <VocabSelectPopover source="context" />
    </ReviewShell>
  )
}
