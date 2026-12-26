import { IconFlame } from '../VocabIcons.jsx'
import { STAGES } from '../../utils/vocabReview.js'

const DOW = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7']

// Thẻ "Ôn hôm nay": số từ đến hạn + từ mới, chuỗi ngày học, dự báo 7 ngày, phân bố giai đoạn.
export default function TodayPanel({ today, queueCount, onStart }) {
  if (!today) return <div className="vp-today vp-today--loading">Đang tải lịch ôn…</div>
  const total = today.due.length + today.new.length
  const maxF = Math.max(1, ...today.forecast)
  const stTotal = Math.max(1, STAGES.reduce((a, s) => a + (today.stages[s.id] || 0), 0))
  const dow = new Date().getDay()

  return (
    <section className="vp-today">
      <div className="vp-today-main">
        <span className="vp-eyebrow">Ôn hôm nay</span>
        {queueCount === 0 ? (
          <p className="vp-today-empty">Chưa có từ nào trong hàng ôn. Thêm từ hoặc cả một chủ đề vào ôn — mỗi từ sẽ có lịch ôn riêng,
            quay lại đúng lúc bạn sắp quên (1 ngày → 3 ngày → 1 tuần → 2 tuần → 1 tháng…).</p>
        ) : total === 0 && today.forecast[0] > 0 ? (
          <p className="vp-today-empty"><b>Đã ôn xong lượt này.</b> {today.forecast[0]} từ vừa trả lời sai sẽ quay lại sau ít phút —
            ôn lại ngay khi chúng đến hạn để nhớ chắc hơn.</p>
        ) : total === 0 ? (
          <p className="vp-today-empty"><b>Đã ôn xong hôm nay.</b> Từ tiếp theo đến hạn {today.forecast[1] ? `ngày mai (${today.forecast[1]} từ)` : 'trong vài ngày tới'}.
            {today.newWaiting > 0 && today.newToday >= today.newLimit && ` Còn ${today.newWaiting} từ mới chờ học — mỗi ngày tối đa ${today.newLimit} từ mới.`}</p>
        ) : (
          <div className="vp-today-nums">
            <div><b>{today.due.length}</b><span>từ đến hạn ôn</span></div>
            <div><b>{today.new.length}</b><span>từ mới hôm nay</span></div>
          </div>
        )}
        <div className="vp-today-cta">
          <button className="vp-btn vp-btn--primary" disabled={!total} onClick={onStart}>
            Bắt đầu ôn{total ? ` (${total} từ)` : ''}
          </button>
          <span className="vp-today-streak" title="Số ngày ôn liên tiếp">
            <IconFlame size={15} style={{ color: today.streak ? '#F97316' : '#CBD5E1' }} /> {today.streak} ngày liên tiếp
            {today.reviewedToday > 0 && <em> · hôm nay đã ôn {today.reviewedToday} từ</em>}
          </span>
        </div>
      </div>

      <div className="vp-today-side">
        <div className="vp-today-label">Dự báo 7 ngày</div>
        <div className="vp-forecast">
          {today.forecast.map((n, i) => (
            <div key={i} className="vp-fc-col" title={`${n} từ`}>
              <span className="vp-fc-n">{n || ''}</span>
              <i style={{ height: `${(n / maxF) * 100}%` }} className={i === 0 ? 'is-today' : ''} />
              <span className="vp-fc-d">{i === 0 ? 'Nay' : DOW[(dow + i) % 7]}</span>
            </div>
          ))}
        </div>
        <div className="vp-today-label">Giai đoạn ({queueCount} từ đang ôn)</div>
        <div className="vp-stage-bar">
          {STAGES.map(s => today.stages[s.id] > 0 && (
            <i key={s.id} style={{ width: `${(today.stages[s.id] / stTotal) * 100}%`, background: s.color }} title={`${s.label}: ${today.stages[s.id]}`} />
          ))}
        </div>
        <div className="vp-stage-legend">
          {STAGES.map(s => <span key={s.id}><i style={{ background: s.color }} />{s.label} {today.stages[s.id] || 0}</span>)}
        </div>
      </div>
    </section>
  )
}
