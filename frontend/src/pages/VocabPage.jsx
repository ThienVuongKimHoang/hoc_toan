import { useState, useEffect, useMemo, useCallback, useRef } from 'react'
import { vocabulary, categories } from '../data/vocabulary.js'
import * as vocabStore from '../store/vocabStore.js'
import WordCard from '../components/WordCard.jsx'
import WordModal from '../components/WordModal.jsx'
import QuizMode from '../components/QuizMode.jsx'
import FillBlankPractice from '../components/FillBlankPractice.jsx'
import SentencePractice from '../components/vocab/SentencePractice.jsx'
import FlashcardMode, { IconCards } from '../components/vocab/FlashcardMode.jsx'
import MatchingPuzzle, { IconPuzzle } from '../components/vocab/MatchingPuzzle.jsx'
import ContextReading from '../components/vocab/ContextReading.jsx'
import DailySession from '../components/vocab/DailySession.jsx'
import TodayPanel from '../components/vocab/TodayPanel.jsx'
import { isMature, isDue, buildToday } from '../utils/vocabReview.js'
import {
  IconArrowLeft, IconSearch, IconX, IconTarget, IconPencil, IconRobot,
  IconBookmark, IconTrash, IconList, IconGrid, IconDocument,
} from '../components/VocabIcons.jsx'
import WordRow from '../components/vocab/WordRow.jsx'
import { BANDS, bandOf, bandRank } from '../utils/vocabBand.js'
import '../components/vocab/vocab.css'

// Ôn luyện IELTS (từ vựng) — thử nghiệm riêng tư 1 tài khoản.
// Bộ từ (chỉ C1–C2, band 7–8+): AWL · NAWL · từ chủ đề · cụm Writing/Speaking · "Đời sống" (phần C1+ của bộ 635 từ cũ).

const PAGE_SIZE = 60
const SENTENCE_BATCH = 10
const QUEUE_ADD_MAX = 100   // mỗi từ một request — giới hạn để không bắn hàng nghìn request

const GROUPS = [
  { id: 'all', label: 'Tất cả', desc: 'Toàn bộ kho từ band 7–8 trở lên (C1–C2). Lọc theo band, bộ từ hoặc tìm trực tiếp để ra đúng từ cần học.' },
  { id: 'phrase', label: 'Cụm từ Writing & Speaking', desc: 'Cụm diễn đạt band 7–8 theo chức năng: mô tả biểu đồ (Task 1), lập luận (Task 2) và nói tự nhiên (Speaking). Mỗi cụm có ghi chú khi nào nên dùng.' },
  { id: 'mine', label: 'Từ đã lưu', desc: 'Từ và cụm bạn bôi đen để lưu khi luyện Reading / Writing.' },
  { id: 'awl', label: 'Học thuật AWL', desc: 'Các từ C1–C2 trong Academic Word List – bộ từ học thuật cốt lõi của IELTS Academic, học theo sublist 1 → 10 (sublist 1 phổ biến nhất).' },
  { id: 'topic', label: 'Chủ đề IELTS 7+', desc: 'Từ và collocation C1–C2 theo các chủ đề hay ra trong Writing Task 2 và Speaking Part 3.' },
  { id: 'nawl', label: 'NAWL', desc: 'Các từ C1–C2 trong New Academic Word List – bổ sung từ học thuật mà AWL chưa có.' },
  { id: 'basic', label: 'Đời sống', desc: 'Từ C1–C2 theo các chủ đề đời sống quen thuộc (gia đình, sức khoẻ, văn hoá…).' },
]
// Nhóm cụm từ chia chip chủ đề theo kỹ năng
const PHRASE_SECTIONS = [
  ['Writing Task 1', 'ph-t1-'],
  ['Writing Task 2', 'ph-t2-'],
  ['Speaking', 'ph-sp-'],
]

const STATUS = [
  { id: 'all', label: 'Tất cả' },
  { id: 'new', label: 'Chưa học' },
  { id: 'queue', label: 'Đang ôn' },
  { id: 'due', label: 'Đến hạn' },
  { id: 'learned', label: 'Thuộc lâu' },
]

const SORTS = [
  { id: 'default', label: 'Theo bộ từ' },
  { id: 'az', label: 'A → Z' },
  { id: 'band-asc', label: 'Band thấp → cao' },
  { id: 'band-desc', label: 'Band cao → thấp' },
]
const VIEW_KEY = 'vocab_view'

// Bỏ dấu tiếng Việt để tìm "kinh te" vẫn ra "kinh tế"
// rồi chuẩn hoá về dạng " tu1 tu2 " để chỉ khớp trọn âm tiết ("o nhiem" không khớp "sao nhiem")
const fold = s => ' ' + (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[đĐ]/g, 'd')
  .toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim() + ' '
const groupOf = w => (w.category === 'mine' ? 'mine' : w.source)

// Điểm khớp tìm kiếm (nhỏ = khớp tốt hơn), -1 = không khớp
function matchScore(w, qEn, qVi) {
  const en = w._en
  if (en === qEn) return 0
  if (en.startsWith(qEn)) return 1
  if (w._enWords.some(t => t.startsWith(qEn))) return 2
  if (w._family.some(f => f.startsWith(qEn))) return 3
  if (en.includes(qEn)) return 4
  if (w._colloc.includes(qEn)) return 5
  if (qVi.length > 2) {
    if (w._vi.startsWith(qVi.trimEnd())) return 6          // nghĩa bắt đầu bằng cụm cần tìm
    if (w._vi.includes(qVi.trimEnd())) return 7            // cụm nằm trọn trong nghĩa
  }
  return -1
}

// "Thuộc lâu" = khoảng ôn trong lịch chống quên ≥ 21 ngày (trước đây: đúng ≥ 3 lần)
const isLearned = isMature
const isToday = iso => iso && new Date(iso).toDateString() === new Date().toDateString()

export default function VocabPage({ onBack }) {
  const [group, setGroup] = useState('all')
  const [category, setCategory] = useState(null)       // null = mọi chủ đề trong bộ
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('all')
  const [bands, setBands] = useState([])               // [] = mọi band
  const [sort, setSort] = useState('default')
  const [view, setView] = useState(() => localStorage.getItem(VIEW_KEY) || 'list')
  const [page, setPage] = useState(1)
  const [selectedWord, setSelectedWord] = useState(null)
  const [progress, setProgress] = useState({})
  const [practice, setPractice] = useState(null)       // { kind: 'session'|'flash'|'match'|'context'|'quiz'|'fill'|'sentence', words }
  const [today, setToday] = useState(null)             // lịch "Ôn hôm nay" từ server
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
    vocabStore.getToday().then(t => { if (alive) setToday(t) })
    return () => { alive = false }
  }, [])

  // Lịch hôm nay đổi khi thêm/bớt từ ôn hoặc vừa ôn xong → tải lại (gộp nhiều thay đổi liền nhau)
  const todayTimer = useRef(null)
  const refreshToday = useCallback(() => {
    clearTimeout(todayTimer.current)
    todayTimer.current = setTimeout(() => vocabStore.getToday().then(t => t && setToday(t)), 700)
  }, [])

  // Bộ từ tĩnh + từ tự lưu (id ≥ 100000, category 'mine')
  // Kèm chỉ mục tìm kiếm (_en, _vi…) tính sẵn một lần
  const allWords = useMemo(() => [...vocabulary, ...mine.map(w => ({ ...w, category: 'mine' }))].map((w, i) => {
    const en = w.word.toLowerCase()
    const vi = fold(w.vietnamese)
    return {
      ...w, _i: i, _en: en, _enWords: en.split(/[\s-]+/), _vi: vi,
      _family: (w.family || []).map(f => f.toLowerCase()), _colloc: (w.collocations || []).join(' | ').toLowerCase(),
    }
  }), [mine])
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
    // Bỏ tiến độ của từ đã bị xoá khỏi kho (vd. các từ band thấp)
    const vals = Object.values(progress).filter(p => byId.has(p.wordId))
    return {
      learned: vals.filter(isLearned).length,
      today: vals.filter(p => isToday(p.lastPracticedAt)).length,
    }
  }, [progress, byId])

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

  // Chỉ hiện nút band còn từ (kho chỉ giữ C1–C2; band thấp chỉ còn ở từ tự lưu)
  const presentBands = useMemo(() => {
    const ids = new Set(allWords.map(w => bandOf(w)?.id).filter(Boolean))
    return BANDS.filter(b => ids.has(b.id))
  }, [allWords])
  const groupCats = allCategories.filter(c => c.group === group)
  const activeGroup = GROUPS.find(g => g.id === group) || GROUPS[0]

  const matchStatus = useCallback(w => {
    const p = progress[w.id]
    if (status === 'new') return !p || (!p.inQueue && p.correctCount + p.wrongCount === 0)
    if (status === 'queue') return !!p?.inQueue
    if (status === 'due') return isDue(p)
    if (status === 'learned') return isLearned(p)
    return true
  }, [progress, status])

  const q = search.trim()
  // Bước 1: lọc theo tìm kiếm + trạng thái (dùng chung cho mọi bộ đếm)
  const base = useMemo(() => {
    const qEn = q.toLowerCase()
    const qVi = fold(q)
    const out = []
    for (const w of allWords) {
      let score = 0
      if (qEn) {
        score = matchScore(w, qEn, qVi)
        if (score < 0) continue
      }
      if (matchStatus(w)) out.push({ w, score })
    }
    return out
  }, [allWords, q, matchStatus])

  const inBand = useCallback(w => !bands.length || bands.includes(bandOf(w)?.id), [bands])
  const inGroup = useCallback(w => group === 'all' || groupOf(w) === group, [group])
  const inCat = useCallback(w => !category || w.category === category, [category])

  // Số từ ở mỗi lựa chọn, tính theo các bộ lọc còn lại — biết trước bấm vào ra bao nhiêu từ
  const { bandCounts, groupCounts, catCounts, elsewhere } = useMemo(() => {
    const bc = {}, gc = { all: 0 }, cc = {}
    let other = 0
    for (const { w } of base) {
      const b = inBand(w)
      if (inGroup(w) && inCat(w)) { const id = bandOf(w)?.id; if (id) bc[id] = (bc[id] || 0) + 1 }
      if (b) {
        gc.all++
        const g = groupOf(w)
        gc[g] = (gc[g] || 0) + 1
        if (inGroup(w)) cc[w.category] = (cc[w.category] || 0) + 1
        else other++
      }
    }
    return { bandCounts: bc, groupCounts: gc, catCounts: cc, elsewhere: other }
  }, [base, inBand, inGroup, inCat])

  const filtered = useMemo(() => {
    const rows = base.filter(({ w }) => inBand(w) && inGroup(w) && inCat(w))
    const cmp = {
      default: (a, b) => (q ? a.score - b.score : 0) || a.w._i - b.w._i,
      az: (a, b) => a.w._en.localeCompare(b.w._en),
      'band-asc': (a, b) => bandRank(a.w) - bandRank(b.w) || a.w._i - b.w._i,
      'band-desc': (a, b) => (bandRank(b.w) % 99) - (bandRank(a.w) % 99) || a.w._i - b.w._i,
    }[sort]
    return rows.sort(cmp).map(r => r.w)
  }, [base, inBand, inGroup, inCat, sort, q])

  useEffect(() => { setPage(1) }, [q, category, status, group, bands, sort])
  const paginated = filtered.slice(0, page * PAGE_SIZE)

  const hasFilter = !!q || bands.length > 0 || group !== 'all' || !!category || status !== 'all'
  function resetFilters() {
    setSearch(''); setBands([]); setGroup('all'); setCategory(null); setStatus('all')
  }
  function toggleBand(id) {
    setBands(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]))
  }
  function changeView(v) {
    setView(v)
    localStorage.setItem(VIEW_KEY, v)
  }

  const toggleQueue = useCallback((word) => {
    const next = !queueIds.has(word.id)
    setProgress(prev => {
      const cur = prev[word.id] || { wordId: word.id, correctCount: 0, wrongCount: 0 }
      return { ...prev, [word.id]: { ...cur, inQueue: next } }
    })
    vocabStore.setQueueMembership(word.id, next).then(refreshToday)
  }, [queueIds, refreshToday])

  // Mọi bài luyện đều cập nhật lịch ôn ở server (đúng = Nhớ, sai = Quên) → lấy lại tiến độ server trả về
  const recordResult = useCallback((wordId, correct) => {
    setProgress(prev => {
      const cur = prev[wordId] || { wordId, inQueue: false, correctCount: 0, wrongCount: 0 }
      return { ...prev, [wordId]: { ...cur, correctCount: cur.correctCount + (correct ? 1 : 0), wrongCount: cur.wrongCount + (correct ? 0 : 1), lastPracticedAt: new Date().toISOString() } }
    })
    vocabStore.recordResult(wordId, correct).then(p => p && setProgress(prev => ({ ...prev, [p.wordId]: p })))
  }, [])

  // Một lần ôn trong lịch chống quên (Flashcard / Ghép cặp / Đoạn văn): grade 1–4
  const review = useCallback(async (wordId, grade, mode) => {
    const p = await vocabStore.review(wordId, grade, mode)
    if (p) setProgress(prev => ({ ...prev, [p.wordId]: p }))
    return p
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
    Promise.all(add.map(w => vocabStore.setQueueMembership(w.id, true))).then(refreshToday)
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
    vocabStore.setQueueMembership(wordId, false).then(refreshToday)
  }

  function clearQueue() {
    setProgress(prev => Object.fromEntries(Object.entries(prev).map(([id, p]) => [id, { ...p, inQueue: false }])))
    vocabStore.clearQueue().then(refreshToday)
  }

  // Từ của phiên hôm nay (đến hạn + mới); các nút ôn lẻ dùng bộ này, hôm nay ôn xong thì dùng cả hàng ôn
  // tính lại mỗi phút: từ vừa "Quên" đến hạn lại sau 10 phút thì thẻ tự hiện ra
  const [minuteTick, setMinuteTick] = useState(0)
  useEffect(() => { const t = setInterval(() => setMinuteTick(x => x + 1), 60000); return () => clearInterval(t) }, [])
  const todayView = useMemo(() => buildToday(today, queueWords, progress), [today, queueWords, progress, minuteTick])   // eslint-disable-line react-hooks/exhaustive-deps
  const todayWords = useMemo(
    () => (todayView ? [...todayView.due, ...todayView.new].map(id => byId.get(id)).filter(Boolean) : []), [todayView, byId])
  const pool = todayWords.length ? todayWords : queueWords

  function closePractice() {
    setPractice(null)
    refreshToday()
  }

  function startPractice(kind, words) {
    if ((kind === 'quiz' || kind === 'context') && words.length < 2) return showToast('Cần ít nhất 2 từ cho bài này!', 'error')
    if (kind === 'match' && words.length < 3) return showToast('Cần ít nhất 3 từ để ghép cặp!', 'error')
    if (!words.length) return showToast('Chưa có từ nào để luyện.', 'error')
    const pool = kind === 'sentence' ? [...words].sort(() => Math.random() - 0.5).slice(0, SENTENCE_BATCH) : words
    setPractice({ kind, words: pool })
    setShowQueuePanel(false)
  }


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
                <p>Chỉ gồm từ và cụm band 7–8 trở lên: AWL, NAWL, từ chủ đề và cụm Writing/Speaking. Đặt câu với từ mới để AI chấm và sửa.</p>
              </div>
              <div className="vp-hero-stats">
                <div><b>{vocabulary.length.toLocaleString('vi-VN')}</b><span>Từ trong bộ</span></div>
                <div><b>{stats.learned}</b><span>Thuộc lâu</span></div>
                <div><b>{queueWords.length}</b><span>Đang ôn</span></div>
                <div><b>{stats.today}</b><span>Luyện hôm nay</span></div>
              </div>
            </header>

            <TodayPanel today={todayView} queueCount={queueWords.length}
              onStart={() => todayWords.length && setPractice({ kind: 'session', words: todayWords })} />

            <div className="vp-practice-bar">
              <button className={`vp-btn vp-btn--ghost${queueWords.length ? ' has-badge' : ''}`} onClick={() => setShowQueuePanel(v => !v)}>
                <IconBookmark size={15} /> Hàng ôn tập
                {queueWords.length > 0 && <span className="vp-badge">{queueWords.length}</span>}
              </button>
              <span className="vp-practice-sep" title={todayWords.length ? 'Các bài dưới đây dùng từ của phiên hôm nay' : 'Hôm nay đã ôn xong — luyện thêm với cả hàng ôn'}>
                {todayWords.length ? `Ôn lẻ ${todayWords.length} từ hôm nay:` : 'Luyện thêm cả hàng ôn:'}
              </span>
              <button className="vp-btn vp-btn--ghost" onClick={() => startPractice('flash', pool)} disabled={!pool.length}>
                <IconCards size={15} /> Flashcard
              </button>
              <button className="vp-btn vp-btn--ghost" onClick={() => startPractice('match', pool)} disabled={pool.length < 3}>
                <IconPuzzle size={15} /> Ghép cặp
              </button>
              <button className="vp-btn vp-btn--ghost" onClick={() => startPractice('context', pool)} disabled={pool.length < 2}>
                <IconDocument size={15} /> Đọc trong ngữ cảnh
              </button>
              <button className="vp-btn vp-btn--ghost" onClick={() => startPractice('quiz', pool)} disabled={pool.length < 2}>
                <IconTarget size={15} /> Trắc nghiệm
              </button>
              <button className="vp-btn vp-btn--ghost" onClick={() => startPractice('fill', pool)} disabled={!pool.length}>
                <IconPencil size={15} /> Điền từ
              </button>
              <button className="vp-btn vp-btn--ghost" onClick={() => startPractice('sentence', pool)} disabled={!pool.length}>
                <IconRobot size={15} /> Đặt câu (AI chấm)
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
                placeholder="Tìm từ, họ từ, collocation hoặc nghĩa tiếng Việt (gõ không dấu cũng được)…" />
              {search && <button className="vp-search-clear" onClick={() => setSearch('')} aria-label="Xoá tìm kiếm"><IconX size={14} /></button>}
            </div>

            <div className="vp-filter-row">
              <span className="vp-filter-label">Band IELTS</span>
              <div className="vp-band-chips">
                <button className={`vp-bchip${bands.length === 0 ? ' active' : ''}`} onClick={() => setBands([])}>Mọi band</button>
                {presentBands.map(b => (
                  <button key={b.id} className={`vp-bchip vp-bchip--${b.id}${bands.includes(b.id) ? ' active' : ''}`}
                    title={`Từ cấp ${b.cefr}`} onClick={() => toggleBand(b.id)} aria-pressed={bands.includes(b.id)}>
                    {b.label}<span>{bandCounts[b.id] || 0}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="vp-groups" role="tablist">
              {GROUPS.filter(g => g.id !== 'mine' || mine.length > 0).map(g => (
                <button key={g.id} role="tab" aria-selected={group === g.id}
                  className={`vp-group${group === g.id ? ' active' : ''}`}
                  onClick={() => { setGroup(g.id); setCategory(null) }}>
                  {g.label}
                  <span>{groupCounts[g.id] || 0}</span>
                </button>
              ))}
            </div>
            <p className="vp-group-desc">{activeGroup.desc}</p>

            {groupCats.length > 1 && (
              <div className={`vp-cat-chips${group === 'phrase' ? ' vp-cat-chips--sections' : ''}`}>
                <button className={`vp-cchip${!category ? ' active' : ''}`} onClick={() => setCategory(null)}>Tất cả chủ đề</button>
                {(group === 'phrase'
                  ? PHRASE_SECTIONS.map(([title, prefix]) => [title, groupCats.filter(c => c.id.startsWith(prefix))])
                  : [[null, groupCats]]
                ).map(([title, cats]) => (
                <div key={title || 'all'} className="vp-cat-section">
                {title && <span className="vp-cat-section-title">{title}</span>}
                {cats.map(c => {
                  const st = catStats[c.id] || { total: 0, learned: 0 }
                  const pct = st.total ? Math.round((st.learned / st.total) * 100) : 0
                  return (
                    <button key={c.id} className={`vp-cchip${category === c.id ? ' active' : ''}`}
                      onClick={() => setCategory(category === c.id ? null : c.id)}
                      title={`${st.total} từ · thuộc lâu ${st.learned}`}>
                      {title ? c.label.split(' · ').pop() : c.label}
                      <span className="vp-cchip-n">{catCounts[c.id] || 0}</span>
                      <i className="vp-cchip-bar" style={{ width: `${pct}%` }} />
                    </button>
                  )
                })}
                </div>
                ))}
              </div>
            )}

            <div className="vp-toolbar">
              <div className="vp-seg" role="group" aria-label="Trạng thái">
                {STATUS.map(st => (
                  <button key={st.id} className={status === st.id ? 'active' : ''} onClick={() => setStatus(st.id)}>{st.label}</button>
                ))}
              </div>
              <label className="vp-sort">
                <span>Sắp xếp</span>
                <select value={sort} onChange={e => setSort(e.target.value)}>
                  {SORTS.map(o => <option key={o.id} value={o.id}>{o.id === 'default' && q ? 'Liên quan nhất' : o.label}</option>)}
                </select>
              </label>
              <div className="vp-seg vp-seg--icons" role="group" aria-label="Kiểu hiển thị">
                <button className={view === 'list' ? 'active' : ''} onClick={() => changeView('list')} title="Danh sách gọn" aria-label="Danh sách gọn"><IconList size={15} /></button>
                <button className={view === 'grid' ? 'active' : ''} onClick={() => changeView('grid')} title="Dạng thẻ" aria-label="Dạng thẻ"><IconGrid size={15} /></button>
              </div>
              <span className="vp-results-info">
                <b>{filtered.length.toLocaleString('vi-VN')}</b> từ
                {hasFilter && <button className="vp-reset" onClick={resetFilters}>Bỏ lọc</button>}
              </span>
            </div>

            {filtered.length > 0 && (
              <div className="vp-list-actions">
                {filtered.length <= QUEUE_ADD_MAX ? (
                  <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={() => addAllToQueue(filtered)}>
                    <IconBookmark size={13} /> Thêm {filtered.length > 1 ? `${filtered.length} từ này` : 'từ này'} vào ôn
                  </button>
                ) : (
                  <span className="vp-hint">Lọc còn ≤ {QUEUE_ADD_MAX} từ để thêm cả loạt vào hàng ôn</span>
                )}
                <button className="vp-btn vp-btn--sm vp-btn--primary" onClick={() => startPractice('sentence', filtered)}>
                  <IconRobot size={13} /> Đặt câu với {Math.min(SENTENCE_BATCH, filtered.length)} từ ngẫu nhiên
                </button>
              </div>
            )}

            {filtered.length === 0 ? (
              <div className="vp-empty">
                <p>Không có từ nào phù hợp.</p>
                {elsewhere > 0 && (
                  <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={() => { setGroup('all'); setCategory(null) }}>
                    Có {elsewhere} kết quả ở bộ từ khác — xem tất cả
                  </button>
                )}
              </div>
            ) : (
              <>
                {view === 'list' ? (
                  <div className="vp-rows">
                    {paginated.map(word => (
                      <WordRow key={word.id} word={word} onClick={setSelectedWord}
                        inQueue={queueIds.has(word.id)} learned={isLearned(progress[word.id])} />
                    ))}
                  </div>
                ) : (
                  <div className="vp-grid">
                    {paginated.map(word => (
                      <WordCard key={word.id} word={word} onClick={setSelectedWord}
                        inQueue={queueIds.has(word.id)} learned={isLearned(progress[word.id])} />
                    ))}
                  </div>
                )}
                {paginated.length < filtered.length && (
                  <div className="vp-load-more-wrap">
                    <button className="vp-btn vp-btn--ghost" onClick={() => setPage(p => p + 1)}>
                      Xem thêm ({(filtered.length - paginated.length).toLocaleString('vi-VN')} từ còn lại)
                    </button>
                  </div>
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
          onOpenContext={id => { setSelectedWord(null); setPractice({ kind: 'context', words: queueWords, contextId: id }) }}
          onDelete={selectedWord.source === 'mine' ? deleteMineWord : undefined}
          onClose={() => setSelectedWord(null)}
        />
      )}

      {practice?.kind === 'session' && (
        <DailySession words={practice.words} progress={progress} onReview={review} onClose={closePractice} />
      )}
      {practice?.kind === 'flash' && (
        <FlashcardMode words={practice.words} progress={progress} onReview={review} onClose={closePractice} />
      )}
      {practice?.kind === 'match' && (
        <MatchingPuzzle words={practice.words} progress={progress} onReview={review} onClose={closePractice} />
      )}
      {practice?.kind === 'context' && (
        <ContextReading words={practice.words} progress={progress} onReview={review} onClose={closePractice} contextId={practice.contextId} />
      )}
      {practice?.kind === 'quiz' && (
        <QuizMode queueWords={practice.words} allWords={allWords} onClose={closePractice} onRecordResult={recordResult} />
      )}
      {practice?.kind === 'fill' && (
        <FillBlankPractice words={practice.words} onClose={closePractice} onRecordResult={recordResult} />
      )}
      {practice?.kind === 'sentence' && (
        <SentencePractice words={practice.words} onClose={closePractice} onProgress={applyServerProgress} />
      )}

      {toast && <div className={`vp-toast vp-toast--${toast.type}`}>{toast.msg}</div>}
    </div>
  )
}
