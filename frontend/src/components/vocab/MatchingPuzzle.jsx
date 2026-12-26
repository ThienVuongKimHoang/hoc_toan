import { useEffect, useMemo, useRef, useState } from 'react'
import ReviewShell from './ReviewShell.jsx'
import { IconCheck, IconRefresh } from '../VocabIcons.jsx'
import { clozeOf, shuffle } from '../../utils/vocabReview.js'

const PAIRS = 6

export const IconPuzzle = ({ size = 17 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M4 7h4a2 2 0 1 1 4 0h4v4a2 2 0 1 1 0 4v4h-4a2 2 0 1 0-4 0H4v-4a2 2 0 1 0 0-4V7Z" />
  </svg>
)

// Chia thành các vòng ≤ 6 cặp; vòng cuối quá ít (< 3) thì dồn vào vòng trước
function makeRounds(words) {
  const ws = shuffle(words)
  const rounds = []
  for (let i = 0; i < ws.length; i += PAIRS) rounds.push(ws.slice(i, i + PAIRS))
  if (rounds.length > 1 && rounds[rounds.length - 1].length < 3) {
    const last = rounds.pop()
    rounds[rounds.length - 1].push(...last)
  }
  return rounds
}

const fmtSec = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`

export default function MatchingPuzzle({ words, onReview, onDone, onClose, session }) {
  const [kind, setKind] = useState(null)              // 'meaning' | 'cloze' — chọn trước khi chơi
  const rounds = useMemo(() => makeRounds(words), [words])
  const [r, setR] = useState(0)
  const [right, setRight] = useState([])
  const [pickL, setPickL] = useState(null)
  const [pickR, setPickR] = useState(null)
  const [matched, setMatched] = useState(() => new Set())
  const [wrongFlash, setWrongFlash] = useState(null)
  const [missed, setMissed] = useState(() => new Set())   // từ từng ghép sai (cả lượt)
  const [mistakes, setMistakes] = useState(0)
  const [start, setStart] = useState(null)
  const [now, setNow] = useState(Date.now())
  const [finished, setFinished] = useState(false)
  const saving = useRef(false)

  const round = rounds[r] || []
  const clozeReady = words.filter(w => clozeOf(w)).length
  const rightText = w => (kind === 'cloze' && clozeOf(w)) || w.vietnamese

  useEffect(() => {
    if (!kind) return
    setRight(shuffle(round))
    setMatched(new Set()); setPickL(null); setPickR(null)
    if (!start) setStart(Date.now())
  }, [r, kind])   // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!start || finished) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [start, finished])

  // chọn đủ 1 trái + 1 phải → kiểm tra
  useEffect(() => {
    if (pickL == null || pickR == null) return
    if (pickL === pickR) {
      const next = new Set(matched); next.add(pickL)
      setMatched(next); setPickL(null); setPickR(null)
      if (next.size === round.length) finishRound()
    } else {
      setMistakes(m => m + 1)
      setMissed(s => new Set(s).add(pickL).add(pickR))
      setWrongFlash([pickL, pickR])
      setTimeout(() => { setWrongFlash(null); setPickL(null); setPickR(null) }, 550)
    }
  }, [pickL, pickR])   // eslint-disable-line react-hooks/exhaustive-deps

  async function finishRound() {
    if (saving.current) return
    saving.current = true
    // ghép sai lần nào (ở cả hai phía) → điểm 1, còn lại 3
    await Promise.all(round.map(w => onReview(w.id, missed.has(w.id) ? 1 : 3, 'matching')))
    saving.current = false
    setTimeout(() => {
      if (r + 1 < rounds.length) setR(r + 1)
      else if (onDone) onDone({ reviewed: words.length, mistakes })
      else setFinished(true)
    }, 450)
  }

  const elapsed = start ? Math.round((now - start) / 1000) : 0

  if (!kind) {
    return (
      <ReviewShell icon={<IconPuzzle />} title="Ghép cặp" session={session} onClose={onClose}>
        <p className="vp-mp-intro">Ghép mỗi từ với đúng nghĩa của nó, càng nhanh và càng ít lỗi càng tốt. {words.length} từ, chia {rounds.length} vòng.</p>
        <div className="vp-mp-kinds">
          <button className="vp-mp-kind" onClick={() => setKind('meaning')}>
            <b>Từ ↔ Nghĩa tiếng Việt</b><span>Nhận ra nghĩa của từ</span>
          </button>
          <button className="vp-mp-kind" disabled={clozeReady < words.length / 2} onClick={() => setKind('cloze')}
            title={clozeReady < words.length / 2 ? 'Nhiều từ chưa có câu ví dụ phù hợp' : ''}>
            <b>Từ ↔ Câu có chỗ trống</b><span>Khó hơn: biết dùng từ trong ngữ cảnh</span>
          </button>
        </div>
      </ReviewShell>
    )
  }

  if (finished) {
    const miss = words.filter(w => missed.has(w.id))
    return (
      <ReviewShell icon={<IconPuzzle />} title="Ghép cặp" onClose={onClose}>
        <div className="vp-result-box">
          <h2>Hoàn thành trong {fmtSec(elapsed)}</h2>
          <p className="vp-result-pct">{mistakes} lần ghép sai</p>
          {miss.length > 0 && (
            <div className="vp-mp-missed">
              <span>Cần ôn lại:</span>
              {miss.map(w => <span key={w.id} className="vp-coll"><b>{w.word}</b> — {w.vietnamese}</span>)}
            </div>
          )}
          <div className="vp-result-actions">
            <button className="vp-btn vp-btn--primary" onClick={onClose}><IconCheck size={15} /> Xong</button>
          </div>
        </div>
      </ReviewShell>
    )
  }

  const cls = (id, side) => {
    const c = ['vp-mp-card']
    if (matched.has(id)) c.push('is-done')
    else if (wrongFlash && wrongFlash[side === 'L' ? 0 : 1] === id) c.push('is-wrong')
    else if ((side === 'L' ? pickL : pickR) === id) c.push('is-picked')
    return c.join(' ')
  }

  return (
    <ReviewShell icon={<IconPuzzle />} title="Ghép cặp" session={session} onClose={onClose} wide
      progress={((r + matched.size / Math.max(1, round.length)) / rounds.length) * 100}>
      <div className="vp-counter">
        Vòng {r + 1} / {rounds.length}
        <span className="vp-mp-stats"><span>{fmtSec(elapsed)}</span><span>{mistakes} lỗi</span></span>
      </div>
      <div className="vp-mp-grid">
        <div className="vp-mp-col">
          {round.map(w => (
            <button key={w.id} className={cls(w.id, 'L')} disabled={matched.has(w.id) || !!wrongFlash}
              onClick={() => setPickL(pickL === w.id ? null : w.id)}>
              <b>{w.word}</b>
            </button>
          ))}
        </div>
        <div className="vp-mp-col">
          {right.map(w => (
            <button key={w.id} className={`${cls(w.id, 'R')} vp-mp-card--text`} disabled={matched.has(w.id) || !!wrongFlash}
              onClick={() => setPickR(pickR === w.id ? null : w.id)}>
              {rightText(w)}
            </button>
          ))}
        </div>
      </div>
      <div className="vp-mp-foot">
        <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={() => { setKind(null); setR(0); setMissed(new Set()); setMistakes(0); setStart(null) }}>
          <IconRefresh size={13} /> Đổi kiểu ghép
        </button>
      </div>
    </ReviewShell>
  )
}
