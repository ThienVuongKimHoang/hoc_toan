import { bandOf } from '../../utils/vocabBand.js'

// Nhãn band IELTS của từ, kèm cấp CEFR trong tooltip.
export default function BandBadge({ word }) {
  const b = bandOf(word)
  if (!b) return null
  return (
    <span className={`vp-band vp-band--${b.id}`} title={`Cấp độ ${word.level} · cần khoảng band ${b.label}`}>
      Band {b.short}
    </span>
  )
}
