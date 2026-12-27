import { authHeaders } from '../auth/mockUsers.js'

// Luyện Listening IELTS — fetch wrappers. Server là nguồn dữ liệu duy nhất.
async function call(url, opts = {}) {
  const res = await fetch(url, { ...opts, headers: authHeaders(opts.body ? { 'Content-Type': 'application/json' } : {}) })
  let data = null
  try { data = await res.json() } catch { /* body rỗng */ }
  if (!res.ok) throw new Error(data?.detail || data?.error || `Lỗi ${res.status}`)
  return data
}

export const listTests = () => call('/api/listening/tests')
export const getTest = (id) => call(`/api/listening/tests/${id}`)
export const deleteTest = (id) => call(`/api/listening/tests/${id}`, { method: 'DELETE' })
// Tạo đề chạy nền 2–3 phút → trả { jobId }, hỏi tiến độ bằng getJob
export const createTest = (mode, topicHint, level) =>
  call('/api/listening/tests', { method: 'POST', body: JSON.stringify({ mode, topicHint, level }) })
export const getJob = (jobId) => call(`/api/listening/jobs/${jobId}`)
export const submitTest = (id, answers) =>
  call(`/api/listening/tests/${id}/submit`, { method: 'POST', body: JSON.stringify({ answers }) })

// Audio cần đăng nhập → <audio src> không gửi được header, nên tải về thành blob URL.
// Nhớ URL.revokeObjectURL khi rời trang.
export async function fetchAudio(id, part) {
  const res = await fetch(`/api/listening/tests/${id}/audio/${part}`, { headers: authHeaders() })
  if (!res.ok) throw new Error(`Không tải được audio Part ${part} (lỗi ${res.status})`)
  return URL.createObjectURL(await res.blob())
}

// Bé luyện chép chính tả — tạo bộ mất ~30 giây (chạy thẳng, không qua job)
export const listDictation = () => call('/api/listening/dictation')
export const getDictation = (id) => call(`/api/listening/dictation/${id}`)
export const deleteDictation = (id) => call(`/api/listening/dictation/${id}`, { method: 'DELETE' })
export const createDictation = (level) =>
  call('/api/listening/dictation', { method: 'POST', body: JSON.stringify({ level }) })
export const checkDictation = (id, itemId, text, plays) =>
  call(`/api/listening/dictation/${id}/check`, { method: 'POST', body: JSON.stringify({ itemId, text, plays }) })
export async function fetchDictationAudio(id, itemId) {
  const res = await fetch(`/api/listening/dictation/${id}/audio/${itemId}`, { headers: authHeaders() })
  if (!res.ok) throw new Error(`Không tải được câu nghe (lỗi ${res.status})`)
  return URL.createObjectURL(await res.blob())
}
