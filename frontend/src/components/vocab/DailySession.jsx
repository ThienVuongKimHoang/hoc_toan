import { useMemo, useRef, useState } from 'react'
import FlashcardMode from './FlashcardMode.jsx'
import MatchingPuzzle from './MatchingPuzzle.jsx'
import ContextReading from './ContextReading.jsx'
import ReviewShell from './ReviewShell.jsx'
import { IconTrophy, IconCheck } from '../VocabIcons.jsx'
import { STAGES, STAGE_BY_ID, stageOf, fmtDue, dayDiff } from '../../utils/vocabReview.js'

// Phiên "Ôn hôm nay": Flashcard (nhớ lại) → Ghép cặp (củng cố) → Đoạn văn (gặp trong ngữ cảnh mới)
// → tổng kết. Mỗi bước bỏ qua được; bước không đủ từ (ghép cần ≥ 3, đoạn văn ≥ 2) tự bỏ.
const ORDER = [
  { id: 'flash', min: 1 },
  { id: 'match', min: 3 },
  { id: 'context', min: 2 },
]
const RANK = Object.fromEntries(STAGES.map((s, i) => [s.id, i]))

export default function DailySession({ words, progress, onReview, onClose }) {
  const steps = useMemo(() => ORDER.filter(s => words.length >= s.min), [words.length])
  const [k, setK] = useState(0)
  const before = useRef(Object.fromEntries(words.map(w => [w.id, stageOf(progress[w.id])])))
  const next = () => setK(x => x + 1)
  const session = { step: k + 1, total: steps.length, onSkip: next }
  const step = steps[k]

  if (step?.id === 'flash') return <FlashcardMode words={words} progress={progress} onReview={onReview} onDone={next} onClose={onClose} session={session} />
  if (step?.id === 'match') return <MatchingPuzzle words={words} progress={progress} onReview={onReview} onDone={next} onClose={onClose} session={session} />
  if (step?.id === 'context') return <ContextReading words={words} progress={progress} onReview={onReview} onDone={next} onClose={onClose} session={session} />

  // tổng kết
  const ups = words.filter(w => RANK[stageOf(progress[w.id])] > RANK[before.current[w.id]])
  const forgot = words.filter(w => (progress[w.id]?.lapses || 0) > 0 && progress[w.id]?.intervalDays <= 1)
  const dues = words.map(w => progress[w.id]?.dueAt).filter(Boolean)
  const soon = dues.filter(d => dayDiff(d) <= 0).length              // trả lời sai → quay lại sau 10 phút
  const nextDue = dues.filter(d => dayDiff(d) >= 1).sort()[0]
  const counts = Object.fromEntries(STAGES.map(s => [s.id, words.filter(w => stageOf(progress[w.id]) === s.id).length]))
  return (
    <ReviewShell icon={<IconTrophy size={17} />} title="Ôn hôm nay — tổng kết" onClose={onClose}>
      <div className="vp-result-box">
        <IconTrophy size={40} style={{ color: 'var(--vp-accentDark)' }} />
        <h2>Đã ôn {words.length} từ</h2>
        <div className="vp-sum-stages">
          {STAGES.map(s => counts[s.id] > 0 && (
            <span key={s.id} className="vp-stage-pill" style={{ '--c': s.color }}>{s.label}: {counts[s.id]}</span>
          ))}
        </div>
        {ups.length > 0 && <p className="vp-result-msg">{ups.length} từ lên giai đoạn mới: {ups.slice(0, 8).map(w => w.word).join(', ')}{ups.length > 8 ? '…' : ''}</p>}
        {forgot.length > 0 && <p className="vp-result-msg">{forgot.length} từ hay quên sẽ quay lại sớm: {forgot.slice(0, 6).map(w => w.word).join(', ')}</p>}
        {soon > 0 && <p className="vp-result-msg">{soon} từ trả lời sai sẽ quay lại sau ít phút để ôn lại trong hôm nay.</p>}
        {nextDue && <p className="vp-result-msg">Các từ còn lại hẹn ôn từ <b>{fmtDue(nextDue)}</b>. Ôn đều mỗi ngày để từ chuyển sang "{STAGE_BY_ID.mature.label}".</p>}
        <div className="vp-result-actions">
          <button className="vp-btn vp-btn--primary" onClick={onClose}><IconCheck size={15} /> Xong</button>
        </div>
      </div>
    </ReviewShell>
  )
}
