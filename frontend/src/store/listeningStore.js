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
