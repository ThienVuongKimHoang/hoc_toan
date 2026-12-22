import { authHeaders } from '../auth/mockUsers.js'

// Luyện Reading IELTS — fetch wrappers. Server là nguồn dữ liệu duy nhất.
async function call(url, opts = {}) {
  const res = await fetch(url, { ...opts, headers: authHeaders(opts.body ? { 'Content-Type': 'application/json' } : {}) })
  let data = null
  try { data = await res.json() } catch { /* body rỗng */ }
  if (!res.ok) throw new Error(data?.detail || data?.error || `Lỗi ${res.status}`)
  return data
}

export const listPassages = () => call('/api/reading/passages')
export const getPassage = (id) => call(`/api/reading/passages/${id}`)
export const deletePassage = (id) => call(`/api/reading/passages/${id}`, { method: 'DELETE' })
export const createPassage = (topicHint, types, level) =>
  call('/api/reading/passages', { method: 'POST', body: JSON.stringify({ topicHint, types, level }) })
export const submitPassage = (id, answers, seconds) =>
  call(`/api/reading/passages/${id}/submit`, { method: 'POST', body: JSON.stringify({ answers, seconds }) })
