// Quy đổi cấp độ CEFR của từ sang khoảng band IELTS (theo bảng đối chiếu CEFR ↔ IELTS
// của Cambridge: B1 ≈ 4.0–5.0, B2 ≈ 5.5–6.5, C1 ≈ 7.0–8.0, C2 ≈ 8.5–9.0).
// Nghĩa là: cần khoảng band này thì mới dùng tự nhiên được từ đó.

export const BANDS = [
  { id: 'b5', label: '4.0 – 5.0', short: '≤5', levels: ['A1', 'A2', 'B1'], cefr: 'A2–B1' },
  { id: 'b6', label: '5.5 – 6.5', short: '6', levels: ['B2'], cefr: 'B2' },
  { id: 'b7', label: '7.0 – 8.0', short: '7+', levels: ['C1'], cefr: 'C1' },
  { id: 'b8', label: '8.5 – 9.0', short: '8.5+', levels: ['C2'], cefr: 'C2' },
]

const BY_LEVEL = Object.fromEntries(BANDS.flatMap((b, i) => b.levels.map(l => [l, { ...b, rank: i }])))

/** Band của một từ (null nếu từ chưa có cấp độ, vd. vài từ tự lưu). */
export function bandOf(word) {
  return BY_LEVEL[word?.level] || null
}

/** Thứ tự để sắp xếp theo band; từ chưa có cấp độ xếp cuối. */
export function bandRank(word) {
  return BY_LEVEL[word?.level]?.rank ?? 99
}
