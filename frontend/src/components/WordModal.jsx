import { useState, useEffect } from 'react'
import { generateExamples, listContexts } from '../store/vocabStore.js'
import { STAGE_BY_ID, stageOf, fmtDue } from '../utils/vocabReview.js'
import { tokenizeIpa } from '../utils/ipa.js'
import { IconX, IconSpeaker, IconBookmark, IconBookmarkFilled, IconRobot, IconRefresh, IconEye, IconLoader, IconPencil, IconTrash } from './VocabIcons.jsx'
import { categoryLabel } from '../utils/vocabCategories.js'
import BandBadge from './vocab/BandBadge.jsx'
import { speak } from '../utils/speak.js'


const escapeRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

// Tô đậm từ (và các dạng trong họ từ / dạng chia thì đơn giản) trong câu ví dụ
export function highlightWord(sentence, word, family = []) {
  const forms = [word, ...family].filter(Boolean).sort((a, b) => b.length - a.length).map(escapeRe)
  const re = new RegExp(`(\\b(?:${forms.join('|')})(?:s|es|d|ed|ing)?\\b)`, 'gi')
  return sentence.split(re).map((part, i) => (i % 2 === 1 ? <strong key={i} className="vp-hl">{part}</strong> : part))
}

export default function WordModal({ word, inQueue, progress, onToggleQueue, onPractice, onDelete, onClose, onOpenContext }) {
  const [contexts, setContexts] = useState([])
  useEffect(() => {
    if (!progress?.contextsSeen) return setContexts([])
    let alive = true
    listContexts(word.id).then(r => { if (alive) setContexts(r) }).catch(() => {})
    return () => { alive = false }
  }, [word.id, progress?.contextsSeen])
  const [examples, setExamples] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [revealed, setRevealed] = useState(() => new Set())

  useEffect(() => {
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = '' }
  }, [])

  useEffect(() => { fetchExamples() }, [word.id])

  async function fetchExamples() {
    setLoading(true)
    setError(null)
    setRevealed(new Set())
    try {
      const data = await generateExamples(word.word, word.vietnamese)
      setExamples(data.examples)
    } catch {
      setError('Không thể tạo ví dụ. Vui lòng thử lại.')
    } finally {
      setLoading(false)
    }
  }

  const ipaTokens = word.ipa ? tokenizeIpa(word.ipa) : null

  return (
    <div className="vp-modal-overlay" onClick={onClose}>
      <div className="vp-modal-box" onClick={e => e.stopPropagation()}>
        <button className="vp-modal-close" onClick={onClose} aria-label="Đóng"><IconX size={18} /></button>

        <div className="vp-modal-word-row">
          <h2 className="vp-modal-word">{word.word}</h2>
          <button className="vp-icon-btn" onClick={() => speak(word.word)} title="Phát âm" aria-label="Phát âm">
            <IconSpeaker size={19} />
          </button>
          <button
            className={`vp-btn vp-btn--sm ${inQueue ? 'vp-btn--dark' : 'vp-btn--ghost'}`}
            onClick={() => onToggleQueue(word)}
            title={inQueue ? 'Xóa khỏi hàng ôn tập' : 'Thêm vào hàng ôn tập'}
          >
            {inQueue ? <IconBookmarkFilled size={15} /> : <IconBookmark size={15} />}
            {inQueue ? 'Đang ôn' : 'Thêm vào ôn'}
          </button>
        </div>

        {ipaTokens && (
          <div className="vp-ipa-row">
            <span className="vp-ipa">
              /{ipaTokens.map((t, i) => <span key={i} className={t.kind}>{t.text}</span>)}/
            </span>
            <span className="vp-ipa-legend">
              <span><i className="vp-legend-dot vp-legend-dot--gold" />phụ âm</span>
              <span><i className="vp-legend-dot vp-legend-dot--navy" />nguyên âm</span>
            </span>
          </div>
        )}

        <p className="vp-modal-pos">
          {word.pos}
          <BandBadge word={word} />
        </p>
        <p className="vp-modal-viet">{word.vietnamese}</p>
        <div className="vp-modal-chips">
          {word.category && <span className="vp-chip">{categoryLabel(word.category)}</span>}
          {progress && progress.correctCount + progress.wrongCount > 0 && (
            <span className="vp-chip vp-chip--soft">Đúng {progress.correctCount} · Sai {progress.wrongCount}</span>
          )}
          {progress?.introducedAt && (
            <span className="vp-stage-pill" style={{ '--c': STAGE_BY_ID[stageOf(progress)].color }}
              title={`Khoảng ôn hiện tại: ${Math.round(progress.intervalDays)} ngày`}>
              {STAGE_BY_ID[stageOf(progress)].label}{inQueue && progress.dueAt ? ` · ôn lại ${fmtDue(progress.dueAt)}` : ''}
              {progress.lapses > 0 ? ` · quên ${progress.lapses} lần` : ''}
            </span>
          )}
        </div>
        {contexts.length > 0 && (
          <div className="vp-modal-block">
            <span className="vp-modal-label">Đã gặp trong {contexts.length} đoạn văn</span>
            <div className="vp-ctx-list">
              {contexts.slice(0, 6).map(c => (
                <button key={c.id} className="vp-coll vp-coll--btn" onClick={() => onOpenContext?.(c.id)} disabled={!onOpenContext}>
                  <small>{c.genre}</small> {c.title}
                </button>
              ))}
            </div>
          </div>
        )}

        {word.collocations?.length > 0 && (
          <div className="vp-modal-block">
            <span className="vp-modal-label">{word.source === 'phrase' ? 'Cụm tương tự' : 'Collocations'}</span>
            <div className="vp-colls">{word.collocations.map((c, i) => <span key={i} className="vp-coll">{c}</span>)}</div>
          </div>
        )}
        {word.family?.length > 0 && (
          <div className="vp-modal-block">
            <span className="vp-modal-label">Họ từ</span>
            <div className="vp-colls">{word.family.map((c, i) => <span key={i} className="vp-coll vp-coll--soft">{c}</span>)}</div>
          </div>
        )}

        {word.source === 'mine' && (
          <div className="vp-mine-row">
            <span>Từ bạn đã lưu{word.savedFrom === 'reading' ? ' khi luyện Reading' : word.savedFrom === 'writing' ? ' khi luyện Writing' : word.savedFrom === 'context' ? ' khi đọc đoạn văn ôn từ' : word.savedFrom === 'listening' ? ' khi luyện Listening' : ''}</span>
            {onDelete && <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={() => onDelete(word)}><IconTrash size={13} /> Xoá khỏi kho</button>}
          </div>
        )}
        {word.note && (word.source === 'phrase'
          ? <div className="vp-usage"><b>Cách dùng</b><p>{word.note}</p></div>
          : <p className="vp-mine-note">{word.note}</p>)}

        {onPractice && (
          <button className="vp-btn vp-btn--primary vp-modal-practice" onClick={() => onPractice(word)}>
            <IconPencil size={15} /> Đặt câu với từ này — AI chấm
          </button>
        )}

        {word.example && (
          <div className="vp-pdf-example">
            <span className="vp-pdf-ex-label">Ví dụ</span>
            <span>{highlightWord(word.example, word.word, word.family)}</span>
            <button className="vp-icon-btn vp-icon-btn--sm" onClick={() => speak(word.example)} aria-label="Phát âm ví dụ">
              <IconSpeaker size={15} />
            </button>
          </div>
        )}

        <div className="vp-examples">
          <div className="vp-examples-head">
            <h3><IconRobot size={17} /> Ví dụ do AI tạo</h3>
            <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={fetchExamples} disabled={loading}>
              {loading ? <IconLoader size={14} /> : <IconRefresh size={14} />} Tạo lại
            </button>
          </div>

          {loading && (
            <div className="vp-loading-area">
              <IconLoader size={22} />
              <p>AI đang tạo ví dụ cho "{word.word}"...</p>
            </div>
          )}
          {error && (
            <div className="vp-error-box">
              <p>{error}</p>
              <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={fetchExamples}>Thử lại</button>
            </div>
          )}
          {examples && !loading && (
            <div className="vp-examples-list">
              {examples.map((ex, i) => (
                <div className="vp-example-item" key={i}>
                  <div className="vp-example-en">
                    <span className="vp-ex-num">{i + 1}</span>
                    <p>{highlightWord(ex.english, word.word, word.family)}</p>
                    <button className="vp-icon-btn vp-icon-btn--sm" onClick={() => speak(ex.english)} aria-label="Phát âm">
                      <IconSpeaker size={14} />
                    </button>
                  </div>
                  {revealed.has(i) ? (
                    <p className="vp-example-viet">{ex.vietnamese}</p>
                  ) : (
                    <button className="vp-viet-spoiler" onClick={() => setRevealed(prev => new Set(prev).add(i))}>
                      <IconEye size={14} /> Bấm để xem nghĩa tiếng Việt
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
