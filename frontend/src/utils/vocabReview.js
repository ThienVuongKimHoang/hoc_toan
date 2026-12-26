// Lịch ôn chống quên — phần hiển thị phía client. Thuật toán thật nằm ở vocab_srs.py (server);
// previewIntervals() chỉ là bản sao gọn để in khoảng cách lên nút Flashcard — sửa thì sửa cả hai.

export const STAGES = [
  { id: 'new', label: 'Mới', color: '#94A3B8' },
  { id: 'learning', label: 'Đang học', color: '#F59E0B' },
  { id: 'young', label: 'Đang nhớ', color: '#3B82F6' },
  { id: 'mature', label: 'Thuộc lâu', color: '#10B981' },
]
export const STAGE_BY_ID = Object.fromEntries(STAGES.map(s => [s.id, s]))

export const GRADES = [
  { g: 1, label: 'Quên', key: '1', cls: 'again' },
  { g: 2, label: 'Khó', key: '2', cls: 'hard' },
  { g: 3, label: 'Nhớ', key: '3', cls: 'good' },
  { g: 4, label: 'Dễ', key: '4', cls: 'easy' },
]

export const stageOf = p => p?.stage || (p?.introducedAt ? 'learning' : 'new')
// "Thuộc lâu" = khoảng ôn ≥ 21 ngày — thay cho cách đếm "đúng ≥ 3 lần" trước đây
export const isMature = p => stageOf(p) === 'mature'
export const isDue = p => !!p?.inQueue && !!p?.introducedAt && !!p?.dueAt && new Date(p.dueAt) <= new Date()

const vnDay = d => new Date(d).toLocaleDateString('en-CA', { timeZone: 'Asia/Ho_Chi_Minh' })

export function previewIntervals(p) {
  const iv = p?.intervalDays || 0
  const ease = p?.ease || 2.5
  const intro = !!p?.introducedAt
  const sameDay = intro && p?.lastPracticedAt && vnDay(p.lastPracticedAt) === vnDay(Date.now())
  const early = intro && p?.dueAt && new Date(p.dueAt) > new Date() && p?.lastPracticedAt
  const out = {}
  for (const g of [1, 2, 3, 4]) {
    if (g === 1) { out[g] = '10 phút'; continue }
    if (sameDay) { out[g] = 'giữ lịch'; continue }
    let d
    if (!intro || iv <= 0) d = g === 4 ? 3 : 1
    else d = g === 2 ? Math.max(1, iv * 1.2) : g === 3 ? iv * ease : iv * ease * 1.3
    if (early) {
      const elapsed = Math.max(0, (Date.now() - new Date(p.lastPracticedAt)) / 864e5)
      const mult = { 2: 1.2, 3: ease, 4: ease * 1.3 }[g]
      d = Math.max(iv, Math.min(d, elapsed * mult))
    }
    out[g] = fmtDays(Math.min(365, d))
  }
  return out
}

export function fmtDays(d) {
  if (d < 1.5) return '1 ngày'
  if (d < 30) return `${Math.round(d)} ngày`
  if (d < 365) return `${Math.round(d / 30)} tháng`
  return '1 năm'
}

// Số ngày (theo lịch VN) từ hôm nay tới iso; âm = quá hạn
export const dayDiff = iso => Math.round((new Date(vnDay(iso)) - new Date(vnDay(Date.now()))) / 864e5)

// Lịch "Ôn hôm nay" tính từ tiến độ của các từ CÒN trong kho (bỏ tiến độ của từ đã bị xoá khỏi bộ từ);
// server chỉ cấp số từ mới đã học hôm nay, giới hạn từ mới/ngày, chuỗi ngày học.
export function buildToday(server, queueWords, progress) {
  if (!server) return null
  const qs = queueWords.map(w => ({ w, p: progress[w.id] || {} }))
  const intro = qs.filter(x => x.p.introducedAt)
  const due = intro.filter(x => x.p.dueAt && new Date(x.p.dueAt) <= new Date())
    .sort((a, b) => new Date(a.p.dueAt) - new Date(b.p.dueAt)).map(x => x.w.id)
  const fresh = qs.filter(x => !x.p.introducedAt)
    .sort((a, b) => (a.p.queuedAt || '').localeCompare(b.p.queuedAt || '')).map(x => x.w.id)
  const forecast = Array(7).fill(0)
  for (const x of intro) {
    if (!x.p.dueAt) continue
    const d = Math.max(0, dayDiff(x.p.dueAt))
    if (d < 7) forecast[d]++
  }
  const stages = Object.fromEntries(STAGES.map(s => [s.id, 0]))
  for (const x of qs) stages[stageOf(x.p)]++
  // vừa học từ mới trong phiên mà server chưa kịp tải lại → đếm thêm ở client, lấy số lớn hơn
  const newToday = Math.max(server.newToday, intro.filter(x => dayDiff(x.p.introducedAt) === 0).length)
  const left = Math.max(0, server.newLimit - newToday)
  return { ...server, newToday, due, new: fresh.slice(0, left), newWaiting: fresh.length, forecast, stages }
}

export function fmtDue(iso) {
  if (!iso) return ''
  const diff = dayDiff(iso)
  if (diff <= 0) return 'hôm nay'
  if (diff === 1) return 'ngày mai'
  if (diff < 30) return `${diff} ngày nữa`
  return new Date(iso).toLocaleDateString('vi-VN')
}

export const shuffle = arr => {
  const a = [...arr]
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]]
  }
  return a
}

const escapeRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
function formsRe(word, family = []) {
  const forms = [word, ...family].filter(Boolean).sort((a, b) => b.length - a.length).map(escapeRe)
  return new RegExp(`\\b(?:${forms.join('|')})(?:s|es|d|ed|ing)?\\b`, 'i')
}
// Câu ví dụ có chỗ trống thay cho từ — null nếu câu không chứa từ (không dùng làm câu hỏi được)
export function clozeOf(word) {
  if (!word?.example) return null
  const re = formsRe(word.word, word.family)
  return re.test(word.example) ? word.example.replace(re, '_____') : null
}
