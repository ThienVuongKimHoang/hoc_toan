import { useEffect, useState } from 'react'
import { checkSentence } from '../../store/vocabStore.js'
import { AnnotatedEssay, ANNOT_TYPES } from '../IeltsGrade.jsx'
import { blockReload } from '../../realtime/reloadGuard.js'
import { IconX, IconPencil, IconLoader, IconCheck, IconLightbulb, IconChevronRight, IconRobot } from '../VocabIcons.jsx'

// Bài luyện "Đặt câu với từ": học sinh tự viết 1 câu dùng từ đang học, AI (Qwen trên GPU)
// chấm cách dùng từ + ngữ pháp, chỉ lỗi và đưa câu mẫu. Câu đạt ≥7/10 dùng đúng từ được
// server cộng vào tiến độ của từ đó.

const scoreColor = s => (s >= 8 ? '#059669' : s >= 6 ? '#2563eb' : s >= 4 ? '#d97706' : '#dc2626')

export default function SentencePractice({ words, onClose, onProgress }) {
  const [idx, setIdx] = useState(0)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const [submitted, setSubmitted] = useState('')
  const [error, setError] = useState('')
  const [passed, setPassed] = useState(0)

  const word = words[idx]
  const dirty = busy || !!text.trim()
  useEffect(() => (dirty ? blockReload('vocab-sentence') : undefined), [dirty])
  useEffect(() => {
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = '' }
  }, [])

  const submit = async () => {
    if (!text.trim() || busy) return
    setBusy(true); setError('')
    try {
      const r = await checkSentence(word, text.trim())
      setSubmitted(text.trim())
      setResult(r)
      if (r.progress) onProgress?.(r.progress)
      if (r.usedCorrectly && r.score >= 7) setPassed(p => p + 1)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const next = () => {
    setIdx(i => i + 1); setText(''); setResult(null); setSubmitted(''); setError('')
  }

  if (!word) {
    return (
      <div className="vp-practice-overlay" onClick={onClose}>
        <div className="vp-practice-box" onClick={e => e.stopPropagation()}>
          <div className="vp-sp-done">
            <IconCheck size={34} />
            <h3>Hoàn thành!</h3>
            <p>Bạn đặt câu đạt yêu cầu với <b>{passed}/{words.length}</b> từ.</p>
            <button className="vp-btn vp-btn--primary" onClick={onClose}>Đóng</button>
          </div>
        </div>
      </div>
    )
  }

  const pass = result && result.usedCorrectly && result.score >= 7

  return (
    <div className="vp-practice-overlay">
      <div className="vp-practice-box vp-practice-box--wide">
        <div className="vp-practice-head">
          <span className="vp-practice-title"><IconPencil size={16} /> Đặt câu với từ</span>
          <div className="vp-practice-head-right">
            {words.length > 1 && <span className="vp-sp-count">{idx + 1} / {words.length}</span>}
            <button className="vp-icon-btn" onClick={onClose} aria-label="Đóng"><IconX size={18} /></button>
          </div>
        </div>
        {words.length > 1 && <div className="vp-progress-wrap"><div className="vp-progress-bar" style={{ width: `${(idx / words.length) * 100}%` }} /></div>}

        <div className="vp-sp-target">
          <div className="vp-sp-word">{word.word} <span>{word.pos}</span></div>
          <div className="vp-sp-viet">{word.vietnamese}</div>
          {word.collocations?.length > 0 && (
            <div className="vp-sp-colls">
              {word.collocations.map((c, i) => <span key={i} className="vp-coll">{c}</span>)}
            </div>
          )}
        </div>

        <textarea className="vp-sp-input" rows={3} value={text} disabled={busy}
          placeholder={`Viết 1 câu tiếng Anh có dùng "${word.word}"…`}
          onChange={e => setText(e.target.value)}
          onKeyDown={e => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') submit() }} />
        <div className="vp-sp-bar">
          <span className="vp-sp-hint">Ctrl/⌘ + Enter để chấm</span>
          <button className="vp-btn vp-btn--primary" disabled={busy || !text.trim()} onClick={submit}>
            {busy ? <><IconLoader size={14} /> AI đang chấm…</> : <><IconRobot size={15} /> Chấm câu</>}
          </button>
        </div>
        {error && <div className="vp-error-box"><p>{error}</p></div>}

        {result && (
          <div className="vp-sp-result">
            <div className="vp-sp-score-row">
              <span className="vp-sp-score" style={{ background: scoreColor(result.score) }}>{result.score}/10</span>
              <span className={`vp-sp-verdict ${pass ? 'ok' : ''}`}>
                {pass ? 'Dùng từ chính xác — đã cộng vào tiến độ'
                  : !result.usedTarget ? 'Câu chưa dùng từ cần luyện'
                    : !result.usedCorrectly ? 'Dùng từ chưa đúng' : 'Dùng đúng từ, câu cần chỉnh thêm'}
              </span>
            </div>
            {result.feedback && <p className="vp-sp-feedback">{result.feedback}</p>}

            <AnnotatedEssay text={submitted} corrections={result.errors || []} editable={false} canEdit={false} />
            {result.errors?.length > 0 && (
              <ul className="vp-sp-errors">
                {result.errors.map((e, i) => (
                  <li key={i}>
                    <span className="vp-sp-err-type">{ANNOT_TYPES[e.type] || e.type}</span>
                    <span><s>{e.error}</s> → <b>{e.fix}</b></span>
                    <span className="vp-sp-err-explain">{e.explain}</span>
                  </li>
                ))}
              </ul>
            )}

            {result.corrected && result.corrected.trim() !== submitted && (
              <div className="vp-sp-sample"><span>Câu đã sửa</span><p>{result.corrected}</p></div>
            )}
            {result.better && (
              <div className="vp-sp-sample vp-sp-sample--gold"><span>Câu mẫu band 7.5+</span><p>{result.better}</p></div>
            )}
            {result.collocationTip && (
              <div className="vp-sp-tip"><IconLightbulb size={15} /> <span>{result.collocationTip}</span></div>
            )}

            <div className="vp-sp-foot">
              <button className="vp-btn vp-btn--ghost vp-btn--sm" onClick={() => { setText(result.corrected || submitted); setResult(null) }}>
                Viết lại câu này
              </button>
              <button className="vp-btn vp-btn--primary vp-btn--sm" onClick={next}>
                {idx < words.length - 1 ? <>Từ tiếp theo <IconChevronRight size={14} /></> : 'Xong'}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
