import { authHeaders } from '../auth/mockUsers.js'

// Luyện Speaking IELTS — fetch wrappers. Server là nguồn dữ liệu duy nhất.
async function call(url, opts = {}) {
  const json = opts.body && !(opts.body instanceof FormData)
  const res = await fetch(url, { ...opts, headers: authHeaders(json ? { 'Content-Type': 'application/json' } : {}) })
  let data = null
  try { data = await res.json() } catch { /* body rỗng */ }
  if (!res.ok) throw new Error(data?.detail || data?.error || `Lỗi ${res.status}`)
  return data
}

export const listSets = () => call('/api/speaking/sets')
export const getSet = (id) => call(`/api/speaking/sets/${id}`)
export const deleteSet = (id) => call(`/api/speaking/sets/${id}`, { method: 'DELETE' })
// Sinh đề + thu giọng giám khảo ~10-20 giây (chạy thẳng, không qua job)
export const createSet = (mode, part, topicHint) =>
  call('/api/speaking/sets', { method: 'POST', body: JSON.stringify({ mode, part, topicHint }) })
// Luyện phản xạ / tốc độ nói: mode quick | minute | translate | pace
export const createReflex = ({ mode, level, topicHint, targetWpm }) =>
  call('/api/speaking/reflex', { method: 'POST', body: JSON.stringify({ mode, level, topicHint, targetWpm }) })
// Luyện phát âm: mode pairs | ending | stress | shadow
export const pronInfo = () => call('/api/pron/info')
export const pronStats = () => call('/api/pron/stats')
export const createPron = ({ mode, contrast, topicHint }) =>
  call('/api/pron/sets', { method: 'POST', body: JSON.stringify({ mode, contrast, topicHint }) })
export const savePronQuiz = (id, correct, total, picks) =>
  call(`/api/pron/sets/${id}/quiz`, { method: 'POST', body: JSON.stringify({ correct, total, picks }) })
export const finishTest = (id) => call(`/api/speaking/sets/${id}/finish`, { method: 'POST' })

// Nộp 1 câu trả lời: file ghi âm + các đoạn lặng trình duyệt đo được. Server chuyển thành chữ rồi chấm (~10-20 s).
export function submitAnswer(id, qId, blob, silences, wav) {
  const fd = new FormData()
  fd.append('qId', String(qId))
  const ext = blob.type.includes('ogg') ? 'ogg' : blob.type.includes('mp4') ? 'mp4' : 'webm'
  fd.append('audio', blob, `answer.${ext}`)
  fd.append('silences', JSON.stringify(silences || []))
  if (wav) fd.append('pcm', wav, 'answer.wav')          // luyện phát âm: WAV 16 kHz cho model âm vị
  return call(`/api/speaking/sets/${id}/answer`, { method: 'POST', body: fd })
}

// Audio cần đăng nhập → <audio src> không gửi được header, nên tải về thành blob URL.
async function blobUrl(url, what) {
  const res = await fetch(url, { headers: authHeaders() })
  if (!res.ok) {
    let msg = ''
    try { msg = (await res.json()).detail } catch { /* không phải JSON */ }
    throw new Error(msg || `Không tải được ${what} (lỗi ${res.status})`)
  }
  return URL.createObjectURL(await res.blob())
}
export const fetchQuestionAudio = (id, qId) => blobUrl(`/api/speaking/sets/${id}/audio/${qId}`, 'câu hỏi')
export const fetchAnswerAudio = (id, aid) => blobUrl(`/api/speaking/sets/${id}/answers/${aid}/audio`, 'bản ghi âm')
export const fetchModelAudio = (id, aid) => blobUrl(`/api/speaking/sets/${id}/answers/${aid}/model-audio`, 'câu mẫu')
