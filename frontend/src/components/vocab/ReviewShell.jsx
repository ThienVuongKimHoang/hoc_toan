import { IconX } from '../VocabIcons.jsx'

// Khung chung cho các dạng ôn (Flashcard, Ghép cặp, Đoạn văn). Khi chạy trong phiên "Ôn hôm nay",
// session = { step, total, onSkip } → hiện "Bước 1/3" và nút bỏ qua bước.
export default function ReviewShell({ icon, title, session, onClose, wide, children, progress }) {
  return (
    <div className="vp-practice-overlay">
      <div className={`vp-practice-box vp-review-box${wide ? ' vp-review-box--wide' : ''}`}>
        <div className="vp-practice-head">
          <span className="vp-practice-title">
            {icon} {title}
            {session && <span className="vp-step-tag">Bước {session.step}/{session.total}</span>}
          </span>
          <span className="vp-review-head-actions">
            {session?.onSkip && <button className="vp-btn vp-btn--sm vp-btn--ghost" onClick={session.onSkip}>Bỏ qua bước này</button>}
            <button className="vp-icon-btn" onClick={onClose} aria-label="Đóng"><IconX size={18} /></button>
          </span>
        </div>
        {progress != null && <div className="vp-progress-wrap"><div className="vp-progress-bar" style={{ width: `${progress}%` }} /></div>}
        {children}
      </div>
    </div>
  )
}
