import { useState, useEffect, useMemo, useCallback } from 'react'
import { vocabulary, categories } from '../data/vocabulary.js'
import * as vocabStore from '../store/vocabStore.js'
import WordCard from '../components/WordCard.jsx'
import WordModal from '../components/WordModal.jsx'
import QuizMode from '../components/QuizMode.jsx'
import FillBlankPractice from '../components/FillBlankPractice.jsx'
import SentencePractice from '../components/vocab/SentencePractice.jsx'
import {
  IconArrowLeft, IconSearch, IconX, IconTarget, IconPencil, IconRobot,
  IconBookmark, IconTrash, IconChevronRight,
} from '../components/VocabIcons.jsx'
import '../components/vocab/vocab.css'

// Ôn luyện IELTS (từ vựng) — thử nghiệm riêng tư 1 tài khoản.
// Bộ từ: AWL (10 sublist) · NAWL · từ chủ đề IELTS band 7+ · "Nền tảng" (bộ 635 từ cũ).

const PAGE_SIZE = 48
const SENTENCE_BATCH = 10

const GROUPS = [
  { id: 'mine', label: 'Từ đã lưu', desc: 'Từ và cụm bạn bôi đen để lưu khi luyện Reading / Writing.' },
  { id: 'awl', label: 'Học thuật AWL', desc: 'Academic Word List – 570 họ từ học thuật cốt lõi của IELTS Academic, học theo sublist 1 → 10 (sublist 1 phổ biến nhất).' },
  { id: 'topic', label: 'Chủ đề IELTS 7+', desc: 'Từ và cụm từ C1–C2 theo các chủ đề hay ra trong Writing Task 2 và Speaking Part 3.' },
  { id: 'nawl', label: 'NAWL', desc: 'New Academic Word List – bổ sung các từ học thuật thường gặp mà AWL chưa có.' },
  { id: 'basic', label: 'Nền tảng', desc: 'Bộ từ vựng cơ bản theo chủ đề quen thuộc.' },
]
const STATUS = [
  { id: 'all', label: 'Tất cả' },
  { id: 'new', label: 'Chưa học' },
  { id: 'queue', label: 'Đang ôn' },
  { id: 'learned', label: 'Đã thuộc' },
]

// "Đã thuộc" = trả lời đúng ≥ 3 lần và đúng nhiều hơn sai
export const isLearned = p => !!p && p.correctCount >= 3 && p.correctCount > p.wrongCount
const isToday = iso => iso && new Date(iso).toDateString() === new Date().toDateString()

export default function VocabPage({ onBack }) {
  const [group, setGroup] = useState('awl')
  const [category, setCategory] = useState(null)       // null = lưới chủ đề
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('all')
  const [page, setPage] = useState(1)
  const [selectedWord, setSelectedWord] = useState(null)
  const [progress, setProgress] = useState({})
  const [practice, setPractice] = useState(null)       // { kind: 'quiz'|'fill'|'sentence', words }
  const [showQueuePanel, setShowQueuePanel] = useState(false)
  const [toast, setToast] = useState(null)
  const [mine, setMine] = useState([])          // kho từ riêng (bôi đen khi đọc/viết)

  useEffect(() => {
    let alive = true
    vocabStore.getVocabProgress().then(rows => {
      if (!alive) return
      const map = {}
      for (const r of rows) map[r.wordId] = r
      setProgress(map)
    })
    vocabStore.listMine().then(rows => { if (alive) setMine(rows) }).catch(() => {})
    return () => { alive = false }
  }, [])

  // Bộ từ tĩnh + từ tự lưu (id ≥ 100000, category 'mine')
  const allWords = useMemo(() => [...vocabulary, ...mine.map(w => ({ ...w, category: 'mine' }))], [mine])
  const allCategories = useMemo(
    () => [...categories, { id: 'mine', label: 'Từ đã lưu', group: 'mine', count: mine.length }], [mine])

  function showToast(msg, type = 'info') {
    setToast({ msg, type })
    setTimeout(() => setToast(null), 2500)
  }

  const byId = useMemo(() => new Map(allWords.map(w => [w.id, w])), [allWords])
  const queueWords = useMemo(
    () => Object.values(progress).filter(p => p.inQueue).map(p => byId.get(p.wordId)).filter(Boolean),
    [progress, byId]
  )
  const queueIds = useMemo(() => new Set(queueWords.map(w => w.id)), [queueWords])

  const stats = useMemo(() => {
    const vals = Object.values(progress)
    return {
      learned: vals.filter(isLearned).length,
      today: vals.filter(p => isToday(p.lastPracticedAt)).length,
    }
  }, [progress])

  // Tiến độ từng chủ đề cho lưới thẻ
  const catStats = useMemo(() => {
    const m = {}
    for (const w of allWords) {
      const s = (m[w.category] ||= { total: 0, learned: 0 })
      s.total++
      if (isLearned(progress[w.id])) s.learned++
    }
    return m
  }, [progress, allWords])

  const groupCats = allCategories.filter(c => c.group === group)
  const activeGroup = GROUPS.find(g => g.id === group)
  const activeCat = allCategories.find(c => c.id === category)

  const matchStatus = useCallback(w => {
    const p = progress[w.id]
    if (status === 'new') return !p || (!p.inQueue && p.correctCount + p.wrongCount === 0)
    if (status === 'queue') return !!p?.inQueue
    if (status === 'learned') return isLearned(p)
    return true
  }, [progress, status])

  const q = search.toLowerCase().trim()
  const filtered = useMemo(() => {
    if (!q && !category) return []
    return allWords.filter(w => {
      if (q) {
        const hit = w.word.toLowerCase().includes(q) || w.vietnamese.toLowerCase().includes(q)
        if (!hit) return false
      } else if (w.category !== category) return false
      return matchStatus(w)
    })
  }, [q, category, matchStatus, allWords])

  useEffect(() => { setPage(1) }, [q, category, status])
  const paginated = filtered.slice(0, page * PAGE_SIZE)

  const toggleQueue = useCallback((word) => {
    const next = !queueIds.has(word.id)
    setProgress(prev => {
      const cur = prev[word.id] || { wordId: word.id, correctCount: 0, wrongCount: 0 }
      return { ...prev, [word.id]: { ...cur, inQueue: next } }
    })
    vocabStore.setQueueMembership(word.id, next)
  }, [queueIds])

  const recordResult = useCallback((wordId, correct) => {
    setProgress(prev => {
      const cur = prev[wordId] || { wordId, inQueue: false, correctCount: 0, wrongCount: 0 }
      return { ...prev, [wordId]: { ...cur, correctCount: cur.correctCount + (correct ? 1 : 0), wrongCount: cur.wrongCount + (correct ? 0 : 1), lastPracticedAt: new Date().toISOString() } }
    })
    vocabStore.recordResult(wordId, correct)
  }, [])

  // Kết quả server trả về sau khi AI chấm câu (server đã tự ghi tiến độ)
  const applyServerProgress = useCallback(p => setProgress(prev => ({ ...prev, [p.wordId]: p })), [])

  function addAllToQueue(words) {
    const add = words.filter(w => !queueIds.has(w.id))
    if (!add.length) return showToast('Các từ này đã nằm trong hàng ôn.')
    setProgress(prev => {
      const next = { ...prev }
      for (const w of add) next[w.id] = { ...(prev[w.id] || { wordId: w.id, correctCount: 0, wrongCount: 0 }), inQueue: true }
      return next
    })
    add.forEach(w => vocabStore.setQueueMembership(w.id, true))
    showToast(`Đã thêm ${add.length} từ vào hàng ôn.`)
  }

  async function deleteMineWord(w) {
    if (!window.confirm(`Xoá "${w.word}" khỏi kho từ đã lưu?`)) return
    try {
      await vocabStore.deleteMine(w.id)
      setMine(list => list.filter(x => x.id !== w.id))
      setProgress(prev => { const n = { ...prev }; delete n[w.id]; return n })
      setSelectedWord(null)
      showToast(`Đã xoá "${w.word}".`)
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  function removeFromQueue(wordId) {
    setProgress(prev => prev[wordId] ? { ...prev, [wordId]: { ...prev[wordId], inQueue: false } } : prev)
    vocabStore.setQueueMembership(wordId, false)
  }

  function clearQueue() {
    setProgress(prev => Object.fromEntries(Object.entries(prev).map(([id, p]) => [id, { ...p, inQueue: false }])))
    vocabStore.clearQueue()
  }

  function startPractice(kind, words) {
    if (kind === 'quiz' && words.length < 2) return showToast('Cần ít nhất 2 từ để làm bài kiểm tra!', 'error')
    if (!words.length) return showToast('Chưa có từ nào để luyện.', 'error')
    const pool = kind === 'sentence' ? [...words].sort(() => Math.random() - 0.5).slice(0, SENTENCE_BATCH) : words
    setPractice({ kind, words: pool })
    setShowQueuePanel(false)
  }

  const listWords = filtered
  const showList = !!q || !!category

  return (
    <div className="tool-page">
      <div className="tool-page-topbar">
        <button className="tool-page-back" onClick={onBack}>
          <IconArrowLeft size={16} sw={2.2} /> Quay lại
        </button>
        <span className="tool-page-title">Ôn luyện từ vựng IELTS</span>
      </div>

      <div className="tool-page-content">
        <div className="vp-scroll">
          <div className="vp-wrap">
            <header className="vp-hero">
              <div>
                <span className="vp-eyebrow">IELTS Academic Vocabulary</span>
                <h1>Từ vựng IELTS</h1>
                <p>Học theo Academic Word List, NAWL và từ chủ đề band 7+. Đặt câu với từ mới để AI chấm và sửa.</p>
              </div>
              <div className="vp-hero-stats">
                <div><b>{vocabulary.length.toLocaleString('vi-VN')}</b><span>Từ trong bộ</span></div>
                <div><b>{stats.learned}</b><span>Đã thuộc</span></div>
                <div><b>{queueWords.length}</b><span>Đang ôn</span></div>
                <div><b>{stats.today}</b><span>Luyện hôm nay</span></div>
              </div>
            </header>

            <div className="vp-practice-bar">
              <button className={`vp-btn vp-btn--ghost${queueWords.length ? ' has-badge' : ''}`} onClick={() => setShowQueuePanel(v => !v)}>
                <IconBookmark size={15} /> Hàng ôn tập
                {queueWords.length > 0 && <span className="vp-badge">{queueWords.length}</span>}
              </button>
              <button className="vp-btn vp-btn--primary" onClick={() => startPractice('sentence', queueWords)} disabled={!queueWords.length}>
                <IconRobot size={15} /> Đặt câu (AI chấm)
              </button>
              <button className="vp-btn vp-btn--ghost" onClick={() => startPractice('fill', queueWords)} disabled={!queueWords.length}>
                <IconPencil size={15} /> Điền từ
              </button>
              <button className="vp-btn vp-btn--ghost" onClick={() => startPractice('quiz', queueWords)} disabled={queueWords.length < 2}>
                <IconTarget size={15} /> Trắc nghiệm
              </button>
            </div>

            {showQueuePanel && (
              <div className="vp-queue-panel">
                <div className="vp-queue-panel-head">
                  <h3>Hàng ôn tập ({queueWords.length} từ)</h3>
                  <div className="vp-queue-panel-actions">
                    {queueWords.length > 0 && (
                      <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={clearQueue}><IconTrash size={13} /> Xoá hết</button>
                    )}
                    <button className="vp-icon-btn" onClick={() => setShowQueuePanel(false)} aria-label="Đóng"><IconX size={16} /></button>
                  </div>
                </div>
                {queueWords.length === 0 ? (
                  <p className="vp-queue-empty">Chưa có từ nào. Mở một chủ đề và bấm "Thêm cả chủ đề vào ôn", hoặc thêm từng từ trong chi tiết từ.</p>
                ) : (
                  <div className="vp-queue-list">
                    {queueWords.map(w => (
                      <div className="vp-queue-item" key={w.id}>
                        <span className="vp-qi-word">{w.word}</span>
                        <span className="vp-qi-viet">{w.vietnamese}</span>
                        <button className="vp-icon-btn vp-icon-btn--sm" onClick={() => removeFromQueue(w.id)} aria-label="Xoá khỏi hàng ôn">
                          <IconX size={13} />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            <div className="vp-search vp-search--wide">
              <IconSearch size={16} className="vp-search-icon" />
              <input type="text" value={search} onChange={e => setSearch(e.target.value)}
                placeholder="Tìm trong toàn bộ từ vựng (tiếng Anh hoặc tiếng Việt)…" />
              {search && <button className="vp-search-clear" onClick={() => setSearch('')} aria-label="Xoá tìm kiếm"><IconX size={14} /></button>}
            </div>

            {!q && (
              <div className="vp-groups" role="tablist">
                {GROUPS.filter(g => g.id !== 'mine' || mine.length > 0).map(g => (
                  <button key={g.id} role="tab" aria-selected={group === g.id}
                    className={`vp-group${group === g.id ? ' active' : ''}`}
                    onClick={() => { setGroup(g.id); setCategory(g.id === 'mine' ? 'mine' : null); setStatus('all') }}>
                    {g.label}
                    <span>{allCategories.filter(c => c.group === g.id).reduce((a, c) => a + (c.count || 0), 0)}</span>
                  </button>
                ))}
              </div>
            )}

            {!showList ? (
              <>
                <p className="vp-group-desc">{activeGroup.desc}</p>
                <div className="vp-cat-grid">
                  {groupCats.map(c => {
                    const s = catStats[c.id] || { total: 0, learned: 0 }
                    const pct = s.total ? Math.round((s.learned / s.total) * 100) : 0
                    return (
                      <button key={c.id} className="vp-cat-card" onClick={() => { setCategory(c.id); setStatus('all') }}>
                        <span className="vp-cat-name">{c.label}</span>
                        <span className="vp-cat-meta">{s.total} từ · đã thuộc {s.learned}</span>
                        <span className="vp-cat-bar"><i style={{ width: `${pct}%` }} /></span>
                        <span className="vp-cat-go">Học <IconChevronRight size={14} sw={2.2} /></span>
                      </button>
                    )
                  })}
                </div>
              </>
            ) : (
              <>
                <div className="vp-list-head">
                  {!q && activeCat && activeCat.id !== 'mine' && (
                    <button className="vp-crumb" onClick={() => setCategory(null)}>
                      <IconArrowLeft size={14} sw={2.2} /> {activeGroup.label}
                    </button>
                  )}
                  <h2>{q ? `Kết quả cho "${search.trim()}"` : activeCat?.label}</h2>
                  {!q && listWords.length > 0 && (
                    <div className="vp-list-actions">
                      <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={() => addAllToQueue(listWords)}>
                        <IconBookmark size={13} /> Thêm cả chủ đề vào ôn
                      </button>
                      <button className="vp-btn vp-btn--sm vp-btn--primary" onClick={() => startPractice('sentence', listWords)}>
                        <IconRobot size={13} /> Đặt câu với {Math.min(SENTENCE_BATCH, listWords.length)} từ ngẫu nhiên
                      </button>
                    </div>
                  )}
                </div>

                <div className="vp-status-tabs">
                  {STATUS.map(s => (
                    <button key={s.id} className={`vp-tab${status === s.id ? ' active' : ''}`} onClick={() => setStatus(s.id)}>{s.label}</button>
                  ))}
                  <span className="vp-results-info">{filtered.length} từ</span>
                </div>

                {filtered.length === 0 ? (
                  <div className="vp-empty"><p>Không có từ nào phù hợp.</p></div>
                ) : (
                  <>
                    <div className="vp-grid">
                      {paginated.map(word => (
                        <WordCard key={word.id} word={word} onClick={setSelectedWord}
                          inQueue={queueIds.has(word.id)} learned={isLearned(progress[word.id])} />
                      ))}
                    </div>
                    {paginated.length < filtered.length && (
                      <div className="vp-load-more-wrap">
                        <button className="vp-btn vp-btn--ghost" onClick={() => setPage(p => p + 1)}>
                          Xem thêm ({filtered.length - paginated.length} từ còn lại)
                        </button>
                      </div>
                    )}
                  </>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      {selectedWord && (
        <WordModal
          word={selectedWord}
          inQueue={queueIds.has(selectedWord.id)}
          progress={progress[selectedWord.id]}
          onToggleQueue={toggleQueue}
          onPractice={w => { setSelectedWord(null); setPractice({ kind: 'sentence', words: [w] }) }}
          onDelete={selectedWord.source === 'mine' ? deleteMineWord : undefined}
          onClose={() => setSelectedWord(null)}
        />
      )}

      {practice?.kind === 'quiz' && (
        <QuizMode queueWords={practice.words} allWords={allWords} onClose={() => setPractice(null)} onRecordResult={recordResult} />
      )}
      {practice?.kind === 'fill' && (
        <FillBlankPractice words={practice.words} onClose={() => setPractice(null)} onRecordResult={recordResult} />
      )}
      {practice?.kind === 'sentence' && (
        <SentencePractice words={practice.words} onClose={() => setPractice(null)} onProgress={applyServerProgress} />
      )}

      {toast && <div className={`vp-toast vp-toast--${toast.type}`}>{toast.msg}</div>}
    </div>
  )
}
