import { authHeaders } from '../auth/mockUsers.js'

export async function getVocabProgress() {
  const res = await fetch('/api/vocab-progress', { headers: authHeaders() })
  if (!res.ok) return []
  return res.json()
}

export async function setQueueMembership(wordId, inQueue) {
  const res = await fetch('/api/vocab-progress/queue', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ wordId, inQueue }),
  })
  if (!res.ok) return null
  return res.json()
}

export async function recordResult(wordId, correct) {
  const res = await fetch('/api/vocab-progress/result', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ wordId, correct }),
  })
  if (!res.ok) return null
  return res.json()
}

// Một lần ôn trong lịch chống quên: grade 1 Quên · 2 Khó · 3 Nhớ · 4 Dễ → trả tiến độ mới
export async function review(wordId, grade, mode) {
  const res = await fetch('/api/vocab-progress/review', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ wordId, grade, mode }),
  })
  if (!res.ok) return null
  return res.json()
}

export async function getToday() {
  const res = await fetch('/api/vocab/today', { headers: authHeaders() })
  if (!res.ok) return null
  return res.json()
}

export async function clearQueue() {
  await fetch('/api/vocab-progress/clear-queue', {
    method: 'POST',
    headers: authHeaders(),
  })
}

export async function generateExamples(word, vietnamese) {
  const res = await fetch('/api/vocab/examples', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ word, vietnamese }),
  })
  if (!res.ok) throw new Error('Không tạo được câu ví dụ')
  return res.json()
}

// Bài luyện "Đặt câu với từ" — AI chấm câu; server tự cộng tiến độ khi câu đạt.
export async function checkSentence(word, sentence) {
  const res = await fetch('/api/vocab/check-sentence', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ wordId: word.id, word: word.word, pos: word.pos, vietnamese: word.vietnamese, skill: word.skill, sentence }),
  })
  let data = null
  try { data = await res.json() } catch { /* body rỗng */ }
  if (!res.ok) throw new Error(data?.detail || data?.error || 'Không chấm được câu')
  return data
}

// ─── Kho từ riêng (bôi đen khi đọc/viết) ───
async function jsonCall(url, opts = {}) {
  const res = await fetch(url, { ...opts, headers: authHeaders(opts.body ? { 'Content-Type': 'application/json' } : {}) })
  let data = null
  try { data = await res.json() } catch { /* body rỗng */ }
  if (!res.ok) throw new Error(data?.detail || data?.error || `Lỗi ${res.status}`)
  return data
}
export const listMine = () => jsonCall('/api/vocab/mine')
export const lookupWord = (text, context) =>
  jsonCall('/api/vocab/lookup', { method: 'POST', body: JSON.stringify({ text, context }) })
export const saveMine = (entry, source) =>
  jsonCall('/api/vocab/mine', { method: 'POST', body: JSON.stringify({ entry, source }) })
export const deleteMine = (id) => jsonCall(`/api/vocab/mine/${id}`, { method: 'DELETE' })

// ─── Đoạn văn ngữ cảnh (AI viết lồng các từ đang ôn) ───
export const createContext = (words) =>
  jsonCall('/api/vocab/context', { method: 'POST', body: JSON.stringify({ words: words.map(w => ({ id: w.id, word: w.word, pos: w.pos, vietnamese: w.vietnamese })) }) })
export const listContexts = (wordId) => jsonCall(`/api/vocab/contexts${wordId ? `?wordId=${wordId}` : ''}`)
export const getContext = (id) => jsonCall(`/api/vocab/contexts/${id}`)
