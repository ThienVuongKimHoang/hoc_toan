import { useCallback, useEffect, useRef, useState } from 'react'
import * as vocabStore from '../../store/vocabStore.js'
import './vocab-select.css'

// Bôi đen 1 từ/cụm (≤ 6 từ) bên trong phần tử có thuộc tính data-vocab-select (bài đọc,
// đề Writing, nhận xét của AI, ô viết bài…) → hiện nút "Tra & lưu". Bấm → tra nghĩa theo
// ngữ cảnh rồi lưu vào kho từ vựng:
//   - có sẵn trong bộ từ IELTS (frontend/src/data/vocabulary.js) → chỉ thêm vào hàng ôn
//   - chưa có → AI (GPU) tra nghĩa, IPA, collocation → lưu vào "Từ đã lưu" + hàng ôn
// Đặt <VocabSelectPopover source="reading" /> một lần trong trang.

const MAX_WORDS = 6

let staticVocab = null   // tải lười: bộ từ ~1 MB chỉ cần khi người dùng thật sự tra
async function findStatic(...cands) {
  if (!staticVocab) {
    const m = await import('../../data/vocabulary.js')
    staticVocab = new Map(m.vocabulary.map(w => [w.word.toLowerCase(), w]))
  }
  for (const c of cands) {
    const w = c && staticVocab.get(c.toLowerCase())
    if (w) return w
  }
  return null
}

function sentenceAround(text, start, end) {
  const left = text.slice(0, start)
  const s = Math.max(left.lastIndexOf('. '), left.lastIndexOf('? '), left.lastIndexOf('! '), left.lastIndexOf('\n'))
  const rest = text.slice(end)
  const m = rest.search(/[.?!](\s|$)|\n/)
  return text.slice(s < 0 ? 0 : s + 1, m < 0 ? text.length : end + m + 1).trim().slice(0, 500)
}

function cleanSelection(t) {
  const s = (t || '').replace(/\s+/g, ' ').trim().replace(/^[^\p{L}]+|[^\p{L}]+$/gu, '')
  if (!s || s.length > 60 || !/\p{L}/u.test(s)) return null
  if (s.split(' ').length > MAX_WORDS) return null
  return s
}

function readSelection() {
  const el = document.activeElement
  // Ô nhập liệu: Selection API của DOM không thấy chữ bên trong textarea
  if (el && (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') && el.closest('[data-vocab-select]')) {
    const { selectionStart: a, selectionEnd: b, value } = el
    if (a == null || a === b) return null
    const text = cleanSelection(value.slice(a, b))
    if (!text) return null
    const r = el.getBoundingClientRect()
    return { text, context: sentenceAround(value, a, b), rect: { left: r.left + 16, top: r.top, bottom: r.top + 40 } }
  }
  const sel = window.getSelection()
  if (!sel || sel.isCollapsed || !sel.rangeCount) return null
  const range = sel.getRangeAt(0)
  const node = range.commonAncestorContainer
  const host = (node.nodeType === 1 ? node : node.parentElement)?.closest('[data-vocab-select]')
  if (!host) return null
  const text = cleanSelection(sel.toString())
  if (!text) return null
  const block = (node.nodeType === 1 ? node : node.parentElement).closest('p, li, div') || host
  const full = block.textContent || ''
  const idx = full.indexOf(sel.toString())
  const context = idx >= 0 ? sentenceAround(full, idx, idx + sel.toString().length) : text
  const r = range.getBoundingClientRect()
  return { text, context, rect: { left: r.left, top: r.top, bottom: r.bottom } }
}

export default function VocabSelectPopover({ source }) {
  const [sel, setSel] = useState(null)          // { text, context, rect }
  const [phase, setPhase] = useState('idle')    // idle | loading | ready | saving | saved | error
  const [info, setInfo] = useState(null)        // { entry, staticWord, saved }
  const [error, setError] = useState('')
  const boxRef = useRef(null)

  const close = useCallback(() => { setSel(null); setPhase('idle'); setInfo(null); setError('') }, [])

  useEffect(() => {
    const onUp = (e) => {
      if (boxRef.current?.contains(e.target)) return
      // chờ trình duyệt cập nhật selection sau mouseup
      setTimeout(() => {
        const s = readSelection()
        if (s) { setSel(s); setPhase('idle'); setInfo(null); setError('') } else if (phase !== 'loading' && phase !== 'saving') close()
      }, 10)
    }
    const onKey = (e) => { if (e.key === 'Escape') close() }
    const onScroll = () => { if (phase === 'idle') close() }
    document.addEventListener('mouseup', onUp)
    document.addEventListener('touchend', onUp)
    document.addEventListener('keydown', onKey)
    window.addEventListener('scroll', onScroll, true)
    return () => {
      document.removeEventListener('mouseup', onUp)
      document.removeEventListener('touchend', onUp)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('scroll', onScroll, true)
    }
  }, [phase, close])

  const lookup = async () => {
    setPhase('loading'); setError('')
    try {
      const quick = await findStatic(sel.text)
      if (quick) { setInfo({ staticWord: quick }); setPhase('ready'); return }
      const { entry, saved } = await vocabStore.lookupWord(sel.text, sel.context)
      const staticWord = await findStatic(entry.word)
      setInfo({ entry, saved, staticWord })
      setPhase(saved ? 'saved' : 'ready')
    } catch (e) {
      setError(e.message); setPhase('error')
    }
  }

  const save = async () => {
    setPhase('saving')
    try {
      if (info.staticWord) await vocabStore.setQueueMembership(info.staticWord.id, true)
      else await vocabStore.saveMine(info.entry, source)
      setPhase('saved')
    } catch (e) {
      setError(e.message); setPhase('error')
    }
  }

  if (!sel) return null
  const W = 320
  const left = Math.max(8, Math.min(sel.rect.left, window.innerWidth - W - 8))
  const below = sel.rect.bottom + 8
  const style = below + 260 > window.innerHeight && sel.rect.top > 280
    ? { left, bottom: window.innerHeight - sel.rect.top + 8 }
    : { left, top: below }

  const w = info?.staticWord
  const e = info?.entry
  return (
    <div ref={boxRef} className={`vsp ${phase === 'idle' ? 'vsp--pill' : ''}`} style={style}
      onMouseDown={ev => ev.preventDefault() /* giữ nguyên vùng bôi đen */}>
      {phase === 'idle' ? (
        <button className="vsp-pill" onClick={lookup}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M6 3h12v18l-6-4.5L6 21V3Z" /></svg>
          Tra & lưu “{sel.text.length > 24 ? sel.text.slice(0, 22) + '…' : sel.text}”
        </button>
      ) : (
        <div className="vsp-card">
          <button className="vsp-x" onClick={close} aria-label="Đóng">×</button>
          {phase === 'loading' && <div className="vsp-loading"><span className="vsp-spin" /> Đang tra “{sel.text}”…</div>}
          {phase === 'error' && <div className="vsp-error">{error}</div>}
          {(w || e) && phase !== 'loading' && (
            <>
              <div className="vsp-word">
                {w ? w.word : e.word}
                {(w?.ipa || e?.ipa) && <span className="vsp-ipa">/{w?.ipa || e.ipa}/</span>}
              </div>
              <div className="vsp-meta">
                {(w?.pos || e?.pos)}{(w?.level || e?.level) && <span className="vsp-level">{w?.level || e.level}</span>}
              </div>
              <div className="vsp-viet">{w ? w.vietnamese : e.vietnamese}</div>
              {!w && e.note && <div className="vsp-note">{e.note}</div>}
              {((w?.collocations || e?.collocations) || []).length > 0 && (
                <div className="vsp-colls">{(w?.collocations || e.collocations).slice(0, 3).map((c, i) => <span key={i}>{c}</span>)}</div>
              )}
              <div className="vsp-foot">
                {phase === 'saved' ? (
                  <span className="vsp-ok">✓ {w ? 'Đã thêm vào hàng ôn tập' : 'Đã lưu vào kho từ'}</span>
                ) : (
                  <button className="vsp-save" disabled={phase === 'saving'} onClick={save}>
                    {phase === 'saving' ? 'Đang lưu…' : w ? 'Có trong bộ từ IELTS · Thêm vào hàng ôn' : 'Lưu vào kho từ vựng'}
                  </button>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
