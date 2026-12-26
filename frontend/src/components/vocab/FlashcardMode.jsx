import { useCallback, useEffect, useMemo, useState } from 'react'
import ReviewShell from './ReviewShell.jsx'
import BandBadge from './BandBadge.jsx'
import { highlightWord } from '../WordModal.jsx'
import { IconSpeaker, IconCheck, IconRefresh } from '../VocabIcons.jsx'
import { speak } from '../../utils/speak.js'
import { GRADES, previewIntervals, clozeOf, shuffle, fmtDue, STAGE_BY_ID, stageOf } from '../../utils/vocabReview.js'

const IconCards = ({ size = 17 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="3" y="6" width="14" height="15" rx="2" /><path d="M7 3h12a2 2 0 0 1 2 2v13" />
  </svg>
)
export { IconCards }

const MAX_REPEAT = 2      // từ bấm "Quên" được đưa lại cuối hàng tối đa 2 lần trong một lượt

// Từ mới: mặt trước là từ tiếng Anh. Từ ôn lại: đảo chiều ngẫu nhiên (nghĩa → từ, câu có chỗ trống → từ)
// để không chỉ nhận ra mặt chữ mà phải nhớ ra được từ.
function pickFace(word, p) {
  if (!p?.introducedAt) return 'en'
  const opts = ['en', 'vi']
  if (clozeOf(word)) opts.push('cloze')
  return opts[Math.floor(Math.random() * opts.length)]
}

export default function FlashcardMode({ words, progress, onReview, onDone, onClose, session }) {
  const [cards, setCards] = useState(() => shuffle(words).map(w => ({ w, face: pickFace(w, progress[w.id]), rep: 0 })))
  const [i, setI] = useState(0)
  const [flipped, setFlipped] = useState(false)
  const [busy, setBusy] = useState(false)
  const [tally, setTally] = useState({ 1: 0, 2: 0, 3: 0, 4: 0 })
  const [finished, setFinished] = useState(false)
  const card = cards[i]
  const p = card ? progress[card.w.id] : null
  const preview = useMemo(() => previewIntervals(p), [p])

  const grade = useCallback(async g => {
    if (!card || busy || !flipped) return
    setBusy(true)
    await onReview(card.w.id, g, 'flashcard')
    setTally(t => ({ ...t, [g]: t[g] + 1 }))
    let next = cards
    if (g === 1 && card.rep < MAX_REPEAT) {
      next = [...cards, { ...card, rep: card.rep + 1, face: 'en' }]
      setCards(next)
    }
    setBusy(false)
    setFlipped(false)
    if (i + 1 >= next.length) {
      if (onDone) onDone({ reviewed: words.length })
      else setFinished(true)
    } else setI(i + 1)
  }, [card, busy, flipped, cards, i, onReview, onDone, words.length])

  useEffect(() => {
    function onKey(e) {
      if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return
      if (e.code === 'Space') { e.preventDefault(); setFlipped(f => !f) }
      else if (flipped && ['1', '2', '3', '4'].includes(e.key)) grade(Number(e.key))
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [flipped, grade])

  if (finished) {
    return (
      <ReviewShell icon={<IconCards />} title="Flashcard" onClose={onClose}>
        <div className="vp-result-box">
          <h2>Xong {words.length} thẻ</h2>
          <div className="vp-fc-tally">
            {GRADES.map(x => <span key={x.g} className={`vp-grade-chip vp-grade-chip--${x.cls}`}>{x.label} {tally[x.g]}</span>)}
          </div>
          <p className="vp-result-msg">Từ bấm "Quên" sẽ quay lại sau ít phút; các từ khác được hẹn ôn lại đúng lúc sắp quên.</p>
          <div className="vp-result-actions">
            <button className="vp-btn vp-btn--primary" onClick={onClose}><IconCheck size={15} /> Xong</button>
          </div>
        </div>
      </ReviewShell>
    )
  }
  if (!card) return null

  const w = card.w
  const st = STAGE_BY_ID[stageOf(p)]
  const front = card.face === 'vi'
    ? <><span className="vp-fc-ask">Từ tiếng Anh nào có nghĩa:</span><div className="vp-fc-meaning">{w.vietnamese}</div><span className="vp-fc-pos">{w.pos}</span></>
    : card.face === 'cloze'
      ? <><span className="vp-fc-ask">Từ nào điền vào chỗ trống?</span><div className="vp-fc-cloze">{clozeOf(w)}</div><span className="vp-fc-hint">{w.pos} · {w.vietnamese.length > 40 ? w.vietnamese.slice(0, 38) + '…' : w.vietnamese}</span></>
      : <><div className="vp-fc-word">{w.word}</div>
          <div className="vp-fc-meta">{w.pos} <BandBadge word={w} />
            <button className="vp-icon-btn vp-icon-btn--sm" onClick={e => { e.stopPropagation(); speak(w.word) }} aria-label="Phát âm"><IconSpeaker size={16} /></button>
          </div></>

  return (
    <ReviewShell icon={<IconCards />} title="Flashcard" session={session} onClose={onClose} progress={(i / cards.length) * 100}>
      <div className="vp-counter">
        Thẻ {i + 1} / {cards.length}
        <span className="vp-stage-pill" style={{ '--c': st.color }}>{st.label}{p?.dueAt && p.introducedAt ? ` · hạn ${fmtDue(p.dueAt)}` : ''}</span>
      </div>
      <div className={`vp-fc${flipped ? ' is-flipped' : ''}`} onClick={() => setFlipped(f => !f)} role="button" tabIndex={0}
        aria-label={flipped ? 'Mặt sau thẻ' : 'Bấm để lật thẻ'}>
        <div className="vp-fc-inner">
          <div className="vp-fc-face vp-fc-front">
            {front}
            <span className="vp-fc-tip">Bấm thẻ hoặc phím Space để lật</span>
          </div>
          <div className="vp-fc-face vp-fc-back">
            <div className="vp-fc-word vp-fc-word--sm">{w.word}
              <button className="vp-icon-btn vp-icon-btn--sm" onClick={e => { e.stopPropagation(); speak(w.word) }} aria-label="Phát âm"><IconSpeaker size={15} /></button>
            </div>
            {w.ipa && <div className="vp-fc-ipa">/{w.ipa}/</div>}
            <div className="vp-fc-meaning">{w.vietnamese}</div>
            {w.example && <p className="vp-fc-example">{highlightWord(w.example, w.word, w.family)}</p>}
            {w.collocations?.length > 0 && (
              <div className="vp-colls">{w.collocations.slice(0, 4).map((c, k) => <span key={k} className="vp-coll">{c}</span>)}</div>
            )}
            {w.note && <p className="vp-fc-note">{w.note}</p>}
          </div>
        </div>
      </div>
      {flipped ? (
        <div className="vp-grade-row">
          {GRADES.map(x => (
            <button key={x.g} className={`vp-grade vp-grade--${x.cls}`} disabled={busy} onClick={() => grade(x.g)}>
              <b>{x.label}</b><small>{preview[x.g]}</small><kbd>{x.key}</kbd>
            </button>
          ))}
        </div>
      ) : (
        <div className="vp-grade-row vp-grade-row--hint">
          <button className="vp-btn vp-btn--dark" onClick={() => setFlipped(true)}><IconRefresh size={15} /> Lật thẻ</button>
          <span>Tự nhớ lại trước, rồi lật để kiểm tra và tự chấm.</span>
        </div>
      )}
    </ReviewShell>
  )
}
