import { useCallback, useEffect, useState } from 'react'
import * as ss from '../store/speakingStore.js'
import { BandChip } from '../components/IeltsGrade.jsx'
import { blockReload } from '../realtime/reloadGuard.js'
import MockTest from '../components/speaking/MockTest.jsx'
import Drill from '../components/speaking/Drill.jsx'
import Reflex, { REFLEX_MODES } from '../components/speaking/Reflex.jsx'
import Pronunciation, { PRON_MODES, WeakSounds } from '../components/speaking/Pronunciation.jsx'
import '../components/writing/writing.css'
import '../components/speaking/speaking.css'

// Luyện Speaking IELTS — thử nghiệm riêng tư (cùng tài khoản với Writing/Reading/Listening).
// Thi thử đủ 3 Part hoặc luyện lẻ 1 Part. Ghi âm trên trình duyệt → Whisper chuyển thành chữ → code đo
// độ trôi chảy, ước lượng phát âm; AI chấm từ vựng, ngữ pháp, mạch lạc và viết câu mẫu band 8.

const DRILL_PARTS = [
  [1, 'Part 1', 'Câu hỏi ngắn về bản thân · 6 câu'],
  [2, 'Part 2', 'Cue card · chuẩn bị 1 phút, nói 1–2 phút'],
  [3, 'Part 3', 'Thảo luận trừu tượng · 5 câu'],
]
// Luyện phản xạ & tốc độ nói
const REFLEX = [
  ['quick', 'Hỏi nhanh – đáp ngay', '9 câu Part 1 liên tiếp, nghe xong nói ngay, 20 giây/câu', '~15 giây'],
  ['minute', 'Nói 1 phút không dừng', '3 chủ đề, mỗi lần nói đủ 60 giây, chấm ngay, nói lại được', '~15 giây'],
  ['translate', 'Diễn đạt Việt → Anh', '10 ý tiếng Việt, nói ngay bằng tiếng Anh tự nhiên', '~25 giây'],
  ['pace', 'Đọc to bấm tốc độ', 'Đọc 1 đoạn văn nói, đo từ/phút so với mục tiêu, từ sót, chỗ ngập ngừng', '~30 giây'],
]
// Luyện phát âm
const PRON = [
  ['pairs', 'Cặp âm dễ nhầm', 'ship/sheep, think/sink, light/night… nghe chọn rồi tự nói', '~5 giây'],
  ['ending', 'Âm cuối, -s và -ed', 'Cách đọc đuôi /t/ /d/ /ɪd/, /s/ /z/ /ɪz/; đọc câu, bắt lỗi nuốt âm cuối', '~15 giây'],
  ['stress', 'Trọng âm từ', 'Từ học thuật nhiều âm tiết: chọn âm tiết nhấn, nghe mẫu, tự nói', '~15 giây'],
  ['shadow', 'Nhại câu (shadowing)', 'Nghe câu mẫu kiểu Speaking band 7–8, nói lại, chấm từng âm và nhịp', '~15 giây'],
]
const Wave = ({ size = 22 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><path d="M2 12h2M6 8v8M10 4v16M14 7v10M18 10v4M22 12h-2" /></svg>
)
const modeInfo = m => REFLEX_MODES[m] || PRON_MODES[m]
const LEVELS = [['easy', 'Band 5.5–6'], ['medium', 'Band 6.5–7'], ['hard', 'Band 7.5–8']]
const PACE = [110, 130, 150, 170]
const Bolt = ({ size = 22 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M13 2 4 14h7l-1 8 9-12h-7z" /></svg>
)

const fmtDt = iso => iso ? new Date(iso).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''
const Spinner = () => <span className="wr-spinner" aria-hidden="true" />
const Back = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M19 12H5" /><path d="m12 19-7-7 7-7" /></svg>
)
const Mic = ({ size = 22 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="9" y="2" width="6" height="12" rx="3" /><path d="M5 10a7 7 0 0 0 14 0M12 19v3M8 22h8" /></svg>
)
const Chat = ({ size = 22 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /><path d="M8 9h8M8 13h5" /></svg>
)

const setTitle = s => s.mode === 'test' ? 'Thi thử 3 Part' : modeInfo(s.mode) ? modeInfo(s.mode).short : `Luyện Part ${s.part}`
const setDesc = s => modeInfo(s.mode) ? (s.theme || modeInfo(s.mode).title)
  : [s.p1Topics?.join(', '), s.theme].filter(Boolean).join(' · ')

export default function SpeakingPracticePage({ onBack }) {
  const [list, setList] = useState(null)
  const [open, setOpen] = useState(null)        // id đề đang mở
  const [busy, setBusy] = useState('')           // 'test' | 'drill'
  const [part, setPart] = useState(() => +(localStorage.getItem('speaking_part') || 1))
  const [topic, setTopic] = useState('')
  const [error, setError] = useState('')
  const [rmode, setRmode] = useState(() => localStorage.getItem('speaking_reflex') || 'quick')
  const [rlevel, setRlevel] = useState(() => localStorage.getItem('speaking_reflex_level') || 'medium')
  const [wpm, setWpm] = useState(() => +(localStorage.getItem('speaking_pace_wpm') || 130))
  const [rtopic, setRtopic] = useState('')
  const [pmode, setPmode] = useState(() => localStorage.getItem('speaking_pron') || 'pairs')
  const [contrast, setContrast] = useState(() => localStorage.getItem('speaking_pron_contrast') || '')
  const [ptopic, setPtopic] = useState('')
  const [pinfo, setPinfo] = useState(null)
  const [pstats, setPstats] = useState(null)

  const reload = useCallback(() => {
    ss.listSets().then(setList).catch(e => { setList([]); setError(e.message) })
  }, [])
  useEffect(() => { reload() }, [reload])
  useEffect(() => {
    ss.pronInfo().then(setPinfo).catch(() => setPinfo({ available: false, contrasts: [] }))
    ss.pronStats().then(setPstats).catch(() => {})
  }, [open])
  useEffect(() => (busy ? blockReload('speaking-generate') : undefined), [busy])

  const create = async (mode) => {
    setBusy(mode); setError('')
    try {
      const s = await ss.createSet(mode, mode === 'drill' ? part : 0, mode === 'drill' ? topic.trim() : '')
      setTopic(''); setOpen(s.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy('')
    }
  }
  const createReflex = async () => {
    setBusy('reflex'); setError('')
    try {
      const s = await ss.createReflex({ mode: rmode, level: rlevel, topicHint: rtopic.trim(), targetWpm: wpm })
      setRtopic(''); setOpen(s.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy('')
    }
  }
  const createPron = async (opts) => {
    setBusy('pron'); setError('')
    try {
      const s = await ss.createPron(opts || { mode: pmode, contrast, topicHint: ptopic.trim() })
      setPtopic(''); setOpen(s.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy('')
    }
  }
  const pick = (setter, key) => v => { setter(v); localStorage.setItem(key, v) }
  const remove = async (id) => {
    if (!window.confirm('Xoá đề Speaking này cùng các bản ghi âm?')) return
    try { await ss.deleteSet(id); reload() } catch (e) { setError(e.message) }
  }

  if (open) return <SetView id={open} onClose={() => { setOpen(null); reload() }} />

  return (
    <div className="wr-page">
      <div className="wr-container">
        <button className="wr-back" onClick={onBack}><Back /> Trang chủ</button>
        <header className="wr-hero">
          <span className="wr-eyebrow">IELTS Speaking</span>
          <h1>Luyện Speaking</h1>
          <p>Giám khảo AI đọc câu hỏi, bạn trả lời bằng giọng nói. Máy chuyển lời bạn thành chữ, đo tốc độ nói, chỗ ngắt,
            từ ngập ngừng; AI chấm từ vựng, ngữ pháp, độ mạch lạc theo tiêu chí IELTS, chỉ ra lỗi, nâng cấp câu của bạn và
            cho nghe câu mẫu band 8. Cần micro — nên đeo tai nghe.</p>
        </header>

        <div className="sp-cards">
          <section className="sp-card">
            <div className="sp-card-head">
              <span className="sp-card-icon"><Mic /></span>
              <div>
                <h2>Thi thử Speaking</h2>
                <p>Đủ 3 Part như thi thật, 11–14 phút: Part 1 hai chủ đề, Part 2 cue card có 1 phút chuẩn bị, Part 3 thảo luận.
                  Hết bài có band từng tiêu chí và nhận xét tổng.</p>
              </div>
            </div>
            <button className="wr-btn wr-btn--primary" disabled={!!busy} onClick={() => create('test')}>
              {busy === 'test' ? <><Spinner /> Đang soạn đề và thu giọng giám khảo… (~20 giây)</> : 'Tạo đề thi thử'}
            </button>
          </section>

          <section className="sp-card sp-card--drill">
            <div className="sp-card-head">
              <span className="sp-card-icon"><Chat /></span>
              <div>
                <h2>Luyện từng câu</h2>
                <p>Chọn 1 Part, trả lời từng câu, xem chấm ngay rồi nói lại bao nhiêu lần tuỳ thích để so điểm các lần.</p>
              </div>
            </div>
            <div className="sp-parts">
              {DRILL_PARTS.map(([p, label, desc]) => (
                <button key={p} type="button" disabled={!!busy} className={`sp-part${part === p ? ' on' : ''}`}
                  onClick={() => { setPart(p); localStorage.setItem('speaking_part', p) }}>
                  <b>{label}</b><small>{desc}</small>
                </button>
              ))}
            </div>
            <div className="wr-topic">
              <label htmlFor="sp-topic">Chủ đề <span>(không bắt buộc)</span></label>
              <input id="sp-topic" value={topic} maxLength={120} disabled={!!busy}
                placeholder="vd: technology, environment, travel… — để trống để AI chọn" onChange={e => setTopic(e.target.value)} />
            </div>
            <button className="wr-btn wr-btn--primary" disabled={!!busy} onClick={() => create('drill')}>
              {busy === 'drill' ? <><Spinner /> Đang soạn câu hỏi… (~10 giây)</> : `Luyện Part ${part}`}
            </button>
          </section>
        </div>

        <section className="sp-card sp-card--reflex">
          <div className="sp-card-head">
            <span className="sp-card-icon"><Bolt /></span>
            <div>
              <h2>Phản xạ & tốc độ nói</h2>
              <p>Bài tập ngắn để mở miệng nhanh hơn, nói liền mạch hơn và giữ tốc độ tự nhiên. Đo thời gian phản xạ
                (bao lâu mới bắt đầu nói) và số từ/phút cho từng lần.</p>
            </div>
          </div>
          <div className="sp-parts sp-parts--4">
            {REFLEX.map(([m, label, desc]) => (
              <button key={m} type="button" disabled={!!busy} className={`sp-part${rmode === m ? ' on' : ''}`}
                onClick={() => pick(setRmode, 'speaking_reflex')(m)}>
                <b>{label}</b><small>{desc}</small>
              </button>
            ))}
          </div>
          {(rmode === 'translate' || rmode === 'pace') && (
            <div className="sp-opts">
              <span>Độ khó</span>
              {LEVELS.map(([k, l]) => (
                <button key={k} type="button" disabled={!!busy} className={`sp-pill${rlevel === k ? ' on' : ''}`}
                  onClick={() => pick(setRlevel, 'speaking_reflex_level')(k)}>{l}</button>
              ))}
            </div>
          )}
          {rmode === 'pace' && (
            <div className="sp-opts">
              <span>Tốc độ mục tiêu</span>
              {PACE.map(w => (
                <button key={w} type="button" disabled={!!busy} className={`sp-pill${wpm === w ? ' on' : ''}`}
                  onClick={() => pick(setWpm, 'speaking_pace_wpm')(w)}>{w} từ/phút</button>
              ))}
              <small className="wr-muted-sm">110 chậm rõ · 130–150 tự nhiên · 170 nhanh</small>
            </div>
          )}
          {rmode !== 'quick' && (
            <div className="wr-topic">
              <label htmlFor="sp-rtopic">Chủ đề <span>(không bắt buộc)</span></label>
              <input id="sp-rtopic" value={rtopic} maxLength={120} disabled={!!busy}
                placeholder="vd: work, hometown, technology… — để trống để AI chọn" onChange={e => setRtopic(e.target.value)} />
            </div>
          )}
          <button className="wr-btn wr-btn--primary" disabled={!!busy} onClick={createReflex}>
            {busy === 'reflex' ? <><Spinner /> Đang soạn bài… ({REFLEX.find(x => x[0] === rmode)[3]})</> : `Luyện ${REFLEX.find(x => x[0] === rmode)[1]}`}
          </button>
        </section>

        <section className="sp-card sp-card--pron">
          <div className="sp-card-head">
            <span className="sp-card-icon"><Wave /></span>
            <div>
              <h2>Luyện phát âm</h2>
              <p>Chấm theo <b>từng âm</b> (IPA) bằng model nhận âm vị — không "đoán từ" như máy chuyển giọng nói thành chữ,
                nên bắt được lỗi như /θ/ đọc thành /s/, nuốt âm cuối, thiếu đuôi -s/-ed. Tập trung các âm người Việt hay sai.</p>
            </div>
          </div>
          {pinfo && !pinfo.available && <div className="sp-warn">Bộ chấm phát âm chưa sẵn sàng trên server.</div>}
          <div className="sp-parts sp-parts--4">
            {PRON.map(([m, label, desc]) => (
              <button key={m} type="button" disabled={!!busy} className={`sp-part${pmode === m ? ' on' : ''}`}
                onClick={() => pick(setPmode, 'speaking_pron')(m)}>
                <b>{label}</b><small>{desc}</small>
              </button>
            ))}
          </div>
          {pmode === 'pairs' && pinfo?.contrasts?.length > 0 && (
            <div className="sp-opts">
              <span>Cặp âm</span>
              <button type="button" disabled={!!busy} className={`sp-pill${!contrast ? ' on' : ''}`} onClick={() => pick(setContrast, 'speaking_pron_contrast')('')}>Ngẫu nhiên</button>
              {pinfo.contrasts.map(c => (
                <button key={c.key} type="button" disabled={!!busy} title={c.example} className={`sp-pill${contrast === c.key ? ' on' : ''}`}
                  onClick={() => pick(setContrast, 'speaking_pron_contrast')(c.key)}>{c.label}</button>
              ))}
            </div>
          )}
          {pmode !== 'pairs' && (
            <div className="wr-topic">
              <label htmlFor="sp-ptopic">Chủ đề <span>(không bắt buộc)</span></label>
              <input id="sp-ptopic" value={ptopic} maxLength={120} disabled={!!busy}
                placeholder="vd: education, travel, technology… — để trống để AI chọn" onChange={e => setPtopic(e.target.value)} />
            </div>
          )}
          <button className="wr-btn wr-btn--primary" disabled={!!busy || pinfo?.available === false} onClick={() => createPron()}>
            {busy === 'pron' ? <><Spinner /> Đang soạn bài và thu giọng mẫu… ({PRON.find(x => x[0] === pmode)[3]})</> : `Luyện ${PRON.find(x => x[0] === pmode)[1]}`}
          </button>
        </section>

        <WeakSounds stats={pstats} busy={busy} onPractice={createPron} />

        {error && <div className="wr-error">{error}</div>}

        <section className="wr-history">
          <h3>Đề đã luyện</h3>
          {list == null ? <div className="wr-muted"><Spinner /> Đang tải…</div>
            : list.length === 0 ? <div className="wr-muted">Chưa có đề nào — tạo đề đầu tiên ở trên.</div>
              : (
                <ul>
                  {list.map(s => (
                    <li key={s.id} className="wr-history-item">
                      <button className="wr-history-main" onClick={() => setOpen(s.id)}>
                        <span className={`wr-tag ${s.mode === 'test' ? 'sp-tag' : REFLEX_MODES[s.mode] ? 'sp-tag--reflex' : PRON_MODES[s.mode] ? 'sp-tag--pron' : 'sp-tag--drill'}`}>{setTitle(s)}</span>
                        <span className="wr-history-text">
                          <strong style={{ textTransform: 'none' }}>{setDesc(s) || 'Speaking'}</strong>
                          <span>{s.mode === 'pace' ? (s.done ? 'Đã đọc' : 'Chưa đọc') : `${s.done}/${s.qCount} ${s.mode === 'minute' ? 'chủ đề' : PRON_MODES[s.mode] ? 'mục' : 'câu'} đã nói`}</span>
                        </span>
                        <span className="wr-history-meta">
                          {s.band != null ? <BandChip band={s.band} size="sm" />
                            : s.avgBand != null && (!REFLEX_MODES[s.mode] || s.mode === 'minute') ? <><small>TB</small><BandChip band={s.avgBand} size="sm" /></> : <span>{s.done ? '' : 'Chưa làm'}</span>}
                          <span className="wr-muted-sm">{fmtDt(s.createdAt)}</span>
                        </span>
                      </button>
                      <button className="wr-icon-btn" title="Xoá" onClick={() => remove(s.id)}>
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><path d="M3 6h18" /><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" /><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" /></svg>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
        </section>
      </div>
    </div>
  )
}

function SetView({ id, onClose }) {
  const [set, setSet] = useState(null)
  const [error, setError] = useState('')
  const load = useCallback(() => ss.getSet(id).then(setSet).catch(e => setError(e.message)), [id])
  useEffect(() => { load() }, [load])
  return (
    <div className="wr-page">
      <div className="wr-container">
        <button className="wr-back" onClick={onClose}><Back /> Danh sách đề</button>
        {error && <div className="wr-error">{error}</div>}
        {!set ? !error && <div className="wr-muted"><Spinner /> Đang tải đề…</div> : (
          <>
            <header className="sp-set-head">
              <span className="wr-eyebrow">{setTitle(set)}</span>
              <h1>{PRON_MODES[set.mode] ? set.data.theme : REFLEX_MODES[set.mode] ? (set.mode === 'pace' ? set.data.theme : REFLEX_MODES[set.mode].title)
                : set.data.theme ? set.data.theme.charAt(0).toUpperCase() + set.data.theme.slice(1) : (set.data.p1Topics || []).join(' · ')}</h1>
            </header>
            {PRON_MODES[set.mode] ? <Pronunciation set={set} onChange={load} />
              : REFLEX_MODES[set.mode] ? <Reflex set={set} onChange={load} />
              : set.mode === 'test' ? <MockTest set={set} onChange={load} /> : <Drill set={set} onChange={load} />}
          </>
        )}
      </div>
    </div>
  )
}
