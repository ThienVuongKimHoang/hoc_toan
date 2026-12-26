import { IconBookmarkFilled, IconCheck } from '../VocabIcons.jsx'
import BandBadge from './BandBadge.jsx'
import { categoryLabel } from '../../utils/vocabCategories.js'

// Một dòng gọn trong danh sách từ — dễ lướt nhanh hơn dạng thẻ.
export default function WordRow({ word, onClick, inQueue, learned }) {
  return (
    <button type="button" className={`vp-row${inQueue ? ' in-queue' : ''}${learned ? ' learned' : ''}`} onClick={() => onClick(word)}>
      <span className="vp-row-head">
        <b className="vp-row-word">{word.word}</b>
        {word.pos && <i className="vp-row-pos">{word.pos}</i>}
        {word.ipa && <span className="vp-row-ipa">/{word.ipa}/</span>}
      </span>
      <span className="vp-row-viet">{word.vietnamese}</span>
      <span className="vp-row-meta">
        {word.skill && <span className={`vp-skill vp-skill--${word.skill}`}>{word.skill === 'speaking' ? 'Speaking' : 'Writing'}</span>}
        <span className="vp-row-cat">{categoryLabel(word.category)}</span>
        <BandBadge word={word} />
        {learned && <span className="vp-card-learned" title="Thuộc lâu (khoảng ôn ≥ 21 ngày)"><IconCheck size={12} sw={2.6} /></span>}
        {inQueue && <span className="vp-row-q" title="Đang trong hàng ôn tập"><IconBookmarkFilled size={13} /></span>}
      </span>
    </button>
  )
}
