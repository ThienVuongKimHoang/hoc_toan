import { authHeaders } from '../auth/mockUsers.js'

// Luyện Writing IELTS — fetch wrappers. Server là nguồn dữ liệu duy nhất.

async function call(url, opts = {}) {
  const res = await fetch(url, {
    ...opts,
    headers: authHeaders(opts.body ? { 'Content-Type': 'application/json' } : {}),
  })
  let data = null
  try { data = await res.json() } catch { /* body rỗng */ }
  if (!res.ok) throw new Error(data?.detail || data?.error || `Lỗi ${res.status}`)
  return data
}

export const listPrompts = () => call('/api/writing/prompts')
export const getPrompt = (id) => call(`/api/writing/prompts/${id}`)
export const deletePrompt = (id) => call(`/api/writing/prompts/${id}`, { method: 'DELETE' })

export const createPrompt = (task, topicHint, chartType = '') =>
  call('/api/writing/prompts', { method: 'POST', body: JSON.stringify({ task, topicHint, chartType }) })

export const gradeSentence = (id, stepKey, text) =>
  call(`/api/writing/prompts/${id}/sentence`, { method: 'POST', body: JSON.stringify({ stepKey, text }) })

export const gradeEssay = (id, text) =>
  call(`/api/writing/prompts/${id}/essay`, { method: 'POST', body: JSON.stringify({ text }) })

// Luyện viết câu
export const listSentenceSets = () => call('/api/writing/sentence-sets')
export const getSentenceSet = (id) => call(`/api/writing/sentence-sets/${id}`)
export const deleteSentenceSet = (id) => call(`/api/writing/sentence-sets/${id}`, { method: 'DELETE' })
export const createSentenceSet = (types, topicHint, words) =>
  call('/api/writing/sentence-sets', { method: 'POST', body: JSON.stringify({ types, topicHint, words }) })
export const gradeSentenceItem = (setId, itemId, text) =>
  call(`/api/writing/sentence-sets/${setId}/attempt`, { method: 'POST', body: JSON.stringify({ itemId, text }) })
