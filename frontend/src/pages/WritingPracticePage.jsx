import { useCallback, useEffect, useMemo, useState } from 'react'
import * as ws from '../store/writingStore.js'
import WritingChart from '../components/writing/WritingChart.jsx'
import { AnnotatedEssay, BandChip, CRITERIA_META, ANNOT_TYPES } from '../components/IeltsGrade.jsx'
import { blockReload } from '../realtime/reloadGuard.js'
import VocabSelectPopover from '../components/vocab/VocabSelectPopover.jsx'
import { SentenceDrillCard, SentenceSetList, SentenceSetView } from '../components/writing/SentenceDrill.jsx'
import '../components/writing/writing.css'

// Luyện Writing IELTS — thử nghiệm riêng tư (cùng tài khoản với "Ôn luyện IELTS").
// AI sinh đề Task 1 (biểu đồ) / Task 2 (essay); học sinh luyện TỪNG CÂU theo các bước
// dựng bài rồi mới ghép thành bài hoàn chỉnh để chấm đủ 4 tiêu chí.

const TASK_META = {
  task1: { part: 'Part 1', name: 'Task 1 – Academic', desc: 'Mô tả biểu đồ, bảng số liệu, quy trình, bản đồ · tối thiểu 150 từ · 20 phút', minWords: 150 },
  task2: { part: 'Part 2', name: 'Task 2 – Essay', desc: 'Viết bài luận nêu quan điểm, thảo luận · tối thiểu 250 từ · 40 phút', minWords: 250 },
}
const ESSAY_TYPE_VI = {
  opinion: 'Opinion – Đồng ý / không đồng ý',
  discussion: 'Discussion – Thảo luận 2 quan điểm',
  problem_solution: 'Problem / Solution – Vấn đề & giải pháp',
  advantages: 'Advantages / Disadvantages – Lợi & hại',
  two_part: 'Two-part question – Câu hỏi kép',
}
const CHART_VI = { bar: 'Biểu đồ cột', line: 'Biểu đồ đường', pie: 'Biểu đồ tròn', table: 'Bảng số liệu', mixed: 'Biểu đồ kết hợp', process: 'Quy trình', map: 'Bản đồ' }
const CHART_CHOICES = ['', 'line', 'bar', 'pie', 'table', 'mixed', 'process', 'map']   // '' = ngẫu nhiên theo tỉ lệ đề thật
// Ghép các câu đã luyện thành đoạn văn khi chuyển sang "Viết cả bài"
const PARAGRAPHS = {
  task1: [['intro', 'overview'], ['detail1'], ['detail2', 'compare']],
  task2: [['paraphrase', 'thesis'], ['bp1_topic', 'bp1_support'], ['bp2_topic', 'bp2_support'], ['conclusion']],
}

// Ba tiêu chí chấm 1 câu — band tính bằng công thức cố định ở writing_practice.sentence_band
const RUBRIC = [
  ['accuracy', 'Chính xác', 2, 'Nội dung đúng và đủ cho bước này (với Task 1: khớp số liệu biểu đồ)'],
  ['taskFit', 'Đúng yêu cầu bước', 2, 'Câu có làm đúng việc của bước này không (paraphrase, overview, nêu quan điểm…)'],
  ['range', 'Độ đa dạng từ & cấu trúc', 4, '1 = đúng nhưng phổ thông/học thuộc (band 6) · 2 = tốt (band 7) · 3 = rất tốt (band 8) · 4 = xuất sắc (band 9)'],
]
// Kết quả chấm trước khi đổi thang (chưa có field rubric): range tối đa 3, band = 4 + …
const isOldRubric = r => !r.rubric

const countWords = t => (t.trim().match(/\S+/g) || []).length
const fmtDt = iso => iso ? new Date(iso).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''

/* ─── Icon SVG inline ─── */
const Svg = ({ size = 16, children }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9"
    strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>{children}</svg>
)
const I = {
  back: s => <Svg size={s}><path d="M19 12H5" /><path d="m12 19-7-7 7-7" /></Svg>,
  chart: s => <Svg size={s}><path d="M3 3v18h18" /><rect x="7" y="10" width="3" height="7" /><rect x="12" y="6" width="3" height="11" /><rect x="17" y="13" width="3" height="4" /></Svg>,
  essay: s => <Svg size={s}><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6" /><path d="M8 13h8M8 17h5" /></Svg>,
  spark: s => <Svg size={s}><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1" /></Svg>,
  trash: s => <Svg size={s}><path d="M3 6h18" /><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" /><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2" /></Svg>,
  check: s => <Svg size={s}><polyline points="20 6 9 17 4 12" /></Svg>,
  bulb: s => <Svg size={s}><path d="M9 18h6M10 22h4" /><path d="M12 2a7 7 0 0 0-4 12.7V17h8v-2.3A7 7 0 0 0 12 2Z" /></Svg>,
  arrow: s => <Svg size={s}><path d="M5 12h14" /><path d="m12 5 7 7-7 7" /></Svg>,
  copy: s => <Svg size={s}><rect x="9" y="9" width="13" height="13" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></Svg>,
}

const Spinner = () => <span className="wr-spinner" aria-hidden="true" />

export default function WritingPracticePage({ onBack }) {
  const [list, setList] = useState(null)
  const [openId, setOpenId] = useState(null)
  const [sets, setSets] = useState(null)               // bộ luyện viết câu
  const [openSet, setOpenSet] = useState(null)
  const [setBusy, setSetBusy] = useState(false)
  const [creating, setCreating] = useState(null)       // 'task1' | 'task2' | null
  const [topicHint, setTopicHint] = useState('')
  const [chartType, setChartType] = useState('')
  const [error, setError] = useState('')

  const reloadList = useCallback(() => {
    ws.listPrompts().then(setList).catch(e => { setList([]); setError(e.message) })
    ws.listSentenceSets().then(setSets).catch(() => setSets([]))
  }, [])
  useEffect(() => { reloadList() }, [reloadList])

  useEffect(() => (creating || setBusy ? blockReload('writing-generate') : undefined), [creating, setBusy])

  const create = async (task) => {
    setCreating(task); setError('')
    try {
      const p = await ws.createPrompt(task, topicHint.trim(), task === 'task1' ? chartType : '')
      setTopicHint('')
      setOpenId(p.id)
      reloadList()
    } catch (e) {
      setError(e.message)
    } finally {
      setCreating(null)
    }
  }

  const remove = async (id) => {
    if (!window.confirm('Xoá đề này cùng toàn bộ bài đã làm?')) return
    try { await ws.deletePrompt(id); reloadList() } catch (e) { setError(e.message) }
  }

  const removeSet = async (id) => {
    if (!window.confirm('Xoá bộ câu này cùng toàn bộ bài đã làm?')) return
    try { await ws.deleteSentenceSet(id); reloadList() } catch (e) { setError(e.message) }
  }

  if (openSet) {
    return <SentenceSetView id={openSet} onClose={() => { setOpenSet(null); reloadList() }} />
  }
  if (openId) {
    return <PromptView id={openId} onClose={() => { setOpenId(null); reloadList() }} />
  }

  return (
    <div className="wr-page">
      <div className="wr-container">
        <button className="wr-back" onClick={onBack}>{I.back(16)} Trang chủ</button>
        <header className="wr-hero">
          <span className="wr-eyebrow">IELTS Academic Writing</span>
          <h1>Luyện Writing từng câu</h1>
          <p>AI ra đề theo chuẩn IELTS. Bạn luyện lần lượt từng câu — mở bài, overview, câu chi tiết, luận điểm —
            mỗi câu được chấm band và chỉ rõ chỗ cần sửa. Vững từng câu rồi mới ghép thành bài hoàn chỉnh.</p>
        </header>

        <div className="wr-topic">
          <label htmlFor="wr-topic">Chủ đề mong muốn <span>(không bắt buộc)</span></label>
          <input id="wr-topic" value={topicHint} maxLength={120} disabled={!!creating}
            placeholder="vd: environment, technology, education… — để trống để AI chọn ngẫu nhiên"
            onChange={e => setTopicHint(e.target.value)} />
        </div>

        <div className="wr-task-cards">
          {['task1', 'task2'].map(t => (
            <div key={t} className={`wr-task-card wr-task-card--${t}`}>
              <div className="wr-task-icon">{t === 'task1' ? I.chart(26) : I.essay(26)}</div>
              <div className="wr-task-part">{TASK_META[t].part}</div>
              <h2>{TASK_META[t].name}</h2>
              <p>{TASK_META[t].desc}</p>
              {t === 'task1' && (
                <label className="wr-chart-pick">Dạng đề
                  <select value={chartType} disabled={!!creating} onChange={e => setChartType(e.target.value)}>
                    {CHART_CHOICES.map(c => <option key={c} value={c}>{c ? CHART_VI[c] : 'Ngẫu nhiên'}</option>)}
                  </select>
                </label>
              )}
              <button className="wr-btn wr-btn--primary" disabled={!!creating || setBusy} onClick={() => create(t)}>
                {creating === t ? <><Spinner /> Đang ra đề…</> : <>{I.spark(16)} Tạo đề mới</>}
              </button>
            </div>
          ))}
          <SentenceDrillCard topicHint={topicHint.trim()} disabled={!!creating} onBusy={setSetBusy} onError={setError}
            onCreated={s => { setTopicHint(''); setOpenSet(s.id) }} />
        </div>

        {error && <div className="wr-error">{error}</div>}

        <SentenceSetList list={sets} onOpen={setOpenSet} onDelete={removeSet} />

        <section className="wr-history">
          <h3>Đề đã làm</h3>
          {list == null ? <div className="wr-muted"><Spinner /> Đang tải…</div>
            : list.length === 0 ? <div className="wr-muted">Chưa có đề nào — tạo đề đầu tiên ở trên.</div>
              : (
                <ul>
                  {list.map(p => (
                    <li key={p.id} className="wr-history-item">
                      <button className="wr-history-main" onClick={() => setOpenId(p.id)}>
                        <span className={`wr-tag wr-tag--${p.task}`}>{TASK_META[p.task].part}</span>
                        <span className="wr-history-text">
                          <strong>{p.topic || 'Đề luyện'}</strong>
                          <span>{p.question}</span>
                        </span>
                        <span className="wr-history-meta">
                          <span>{p.stepsDone}/{p.stepCount} câu</span>
                          {p.lastEssayBand != null && <BandChip band={p.lastEssayBand} size="sm" />}
                          <span className="wr-muted-sm">{fmtDt(p.createdAt)}</span>
                        </span>
                      </button>
                      <button className="wr-icon-btn" title="Xoá đề" onClick={() => remove(p.id)}>{I.trash(16)}</button>
                    </li>
                  ))}
                </ul>
              )}
        </section>
      </div>
    </div>
  )
}

/* ═══════════════════ Màn làm 1 đề ═══════════════════ */

function PromptView({ id, onClose }) {
  const [prompt, setPrompt] = useState(null)
  const [error, setError] = useState('')
  const [mode, setMode] = useState('sentence')           // 'sentence' | 'essay'
  const [activeKey, setActiveKey] = useState(null)
  const [drafts, setDrafts] = useState({})               // stepKey → câu đang gõ
  const [essayDraft, setEssayDraft] = useState(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    ws.getPrompt(id).then(p => {
      setPrompt(p)
      const steps = p.data.steps || []
      const done = new Set(p.attempts.filter(a => a.kind === 'sentence').map(a => a.stepKey))
      setActiveKey((steps.find(s => !done.has(s.key)) || steps[0])?.key)
    }).catch(e => setError(e.message))
  }, [id])

  // Đang gõ dở hoặc đang chấm → không cho bản cập nhật tự reload làm mất chữ
  const dirty = !!(busy || Object.values(drafts).some(v => v.trim()) || (essayDraft || '').trim())
  useEffect(() => (dirty ? blockReload('writing-practice') : undefined), [dirty])

  const attemptsByStep = useMemo(() => {
    const m = {}
    for (const a of prompt?.attempts || []) if (a.kind === 'sentence') (m[a.stepKey] ||= []).push(a)
    return m
  }, [prompt])
  const essays = useMemo(() => (prompt?.attempts || []).filter(a => a.kind === 'essay').reverse(), [prompt])

  if (error) return (
    <div className="wr-page"><div className="wr-container">
      <button className="wr-back" onClick={onClose}>{I.back(16)} Danh sách đề</button>
      <div className="wr-error">{error}</div>
    </div></div>
  )
  if (!prompt) return <div className="wr-page"><div className="wr-container wr-muted"><Spinner /> Đang tải đề…</div></div>

  const d = prompt.data
  const task = prompt.task
  const steps = d.steps || []

  const addAttempt = a => setPrompt(p => ({ ...p, attempts: [...p.attempts, a] }))

  const buildEssayFromSentences = () => PARAGRAPHS[task]
    .map(keys => keys.map(k => attemptsByStep[k]?.at(-1)?.text).filter(Boolean).join(' '))
    .filter(Boolean).join('\n\n')

  const switchMode = m => {
    if (m === 'essay' && essayDraft == null) setEssayDraft(essays[0]?.text || buildEssayFromSentences())
    setMode(m)
  }

  return (
    <div className="wr-page">
      {/* data-vocab-select: bôi đen từ ở đề, gợi ý, nhận xét AI hoặc bài viết → tra & lưu vào kho từ */}
      <div className="wr-container wr-container--wide" data-vocab-select>
        <button className="wr-back" onClick={onClose}>{I.back(16)} Danh sách đề</button>

        <div className="wr-prompt-head">
          <span className={`wr-tag wr-tag--${task}`}>{TASK_META[task].part} · {TASK_META[task].name}</span>
          {task === 'task1' && d.chart && <span className="wr-tag wr-tag--soft">{CHART_VI[d.chart.type]}</span>}
          {task === 'task2' && d.essayType && <span className="wr-tag wr-tag--soft">{ESSAY_TYPE_VI[d.essayType]}</span>}
          <span className="wr-muted-sm">Chủ đề: {d.topic}</span>
        </div>

        <div className="wr-question">
          <div className="wr-question-label">{task === 'task1' ? 'You should spend about 20 minutes on this task.' : 'You should spend about 40 minutes on this task.'}</div>
          <p className="wr-question-text">{d.question}</p>
          <div className="wr-question-label">Write at least {TASK_META[task].minWords} words.</div>
          {task === 'task1' && <WritingChart chart={d.chart} />}
        </div>

        <details className="wr-ideas">
          <summary>{I.bulb(16)} Gợi ý ý tưởng & cụm từ hữu ích</summary>
          <div className="wr-ideas-body">
            {(d.keyFeatures?.length > 0 || d.ideas?.length > 0) && (
              <div>
                <h4>{task === 'task1' ? 'Đặc điểm chính nên nhắc trong overview' : 'Ý tưởng có thể dùng'}</h4>
                <ul>{(d.keyFeatures || d.ideas).map((x, i) => <li key={i}>{x}</li>)}</ul>
              </div>
            )}
            {d.usefulPhrases?.length > 0 && (
              <div>
                <h4>Cụm từ hữu ích</h4>
                <div className="wr-chips">{d.usefulPhrases.map((x, i) => <span key={i} className="wr-chip">{x}</span>)}</div>
              </div>
            )}
          </div>
        </details>

        <div className="wr-tabs" role="tablist">
          <button role="tab" aria-selected={mode === 'sentence'} className={mode === 'sentence' ? 'active' : ''} onClick={() => switchMode('sentence')}>
            Luyện từng câu <span className="wr-tab-count">{Object.keys(attemptsByStep).length}/{steps.length}</span>
          </button>
          <button role="tab" aria-selected={mode === 'essay'} className={mode === 'essay' ? 'active' : ''} onClick={() => switchMode('essay')}>
            Viết cả bài {essays[0] && <BandChip band={essays[0].result.overallBand} size="sm" />}
          </button>
        </div>

        {mode === 'sentence' ? (
          <SentenceMode prompt={prompt} steps={steps} activeKey={activeKey} setActiveKey={setActiveKey}
            attemptsByStep={attemptsByStep} drafts={drafts} setDrafts={setDrafts}
            busy={busy} setBusy={setBusy} onAttempt={addAttempt}
            onGoEssay={() => switchMode('essay')} />
        ) : (
          <EssayMode prompt={prompt} draft={essayDraft ?? ''} setDraft={setEssayDraft} essays={essays}
            busy={busy} setBusy={setBusy} onAttempt={addAttempt}
            onRebuild={() => setEssayDraft(buildEssayFromSentences())} />
        )}
      </div>
      <VocabSelectPopover source="writing" />
    </div>
  )
}

/* ─── Chế độ luyện từng câu ─── */

function SentenceMode({ prompt, steps, activeKey, setActiveKey, attemptsByStep, drafts, setDrafts, busy, setBusy, onAttempt, onGoEssay }) {
  const [error, setError] = useState('')
  const idx = Math.max(0, steps.findIndex(s => s.key === activeKey))
  const step = steps[idx]
  const history = attemptsByStep[step.key] || []
  const latest = history.at(-1)
  const draft = drafts[step.key] ?? ''
  const setDraft = v => setDrafts(d => ({ ...d, [step.key]: v }))

  const submit = async () => {
    if (!draft.trim() || busy) return
    setBusy(true); setError('')
    try {
      const a = await ws.gradeSentence(prompt.id, step.key, draft.trim())
      onAttempt(a)
      setDraft('')
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="wr-sentence">
      <ol className="wr-steps">
        {steps.map((s, i) => {
          const last = attemptsByStep[s.key]?.at(-1)
          return (
            <li key={s.key}>
              <button className={`wr-step ${s.key === step.key ? 'active' : ''} ${last ? 'done' : ''}`} onClick={() => { setActiveKey(s.key); setError('') }}>
                <span className="wr-step-num">{last ? I.check(13) : i + 1}</span>
                <span className="wr-step-label">{s.label}</span>
                {last && <BandChip band={last.result.band} size="sm" />}
              </button>
            </li>
          )
        })}
        <li className="wr-steps-foot">
          <button className="wr-btn wr-btn--ghost" onClick={onGoEssay}>Ghép thành bài hoàn chỉnh {I.arrow(14)}</button>
        </li>
      </ol>

      <div className="wr-step-panel">
        <div className="wr-step-head">
          <span className="wr-step-count">Câu {idx + 1}/{steps.length}</span>
          <h3>{step.label}</h3>
          <p>{step.instruction}</p>
          {step.hint && <div className="wr-hint">{I.bulb(15)} <span>{step.hint}</span></div>}
        </div>

        <div className="wr-compose">
          <textarea value={draft} rows={3} disabled={busy}
            placeholder={latest ? 'Viết lại câu này theo gợi ý sửa để luyện tiếp…' : 'Viết câu tiếng Anh của bạn ở đây…'}
            onChange={e => setDraft(e.target.value)}
            onKeyDown={e => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') submit() }} />
          <div className="wr-compose-bar">
            <span className="wr-muted-sm">{countWords(draft)} từ · Ctrl/⌘ + Enter để chấm</span>
            <button className="wr-btn wr-btn--primary" disabled={busy || !draft.trim()} onClick={submit}>
              {busy ? <><Spinner /> AI đang chấm…</> : 'Chấm câu này'}
            </button>
          </div>
          {error && <div className="wr-error">{error}</div>}
        </div>

        {latest && (
          <SentenceResult attempt={latest} onUse={t => setDraft(t)}
            onNext={idx < steps.length - 1 ? () => setActiveKey(steps[idx + 1].key) : onGoEssay}
            nextLabel={idx < steps.length - 1 ? 'Câu tiếp theo' : 'Ghép thành bài'} />
        )}

        {history.length > 1 && (
          <details className="wr-past">
            <summary>Các lần viết trước ({history.length - 1})</summary>
            <ul>
              {history.slice(0, -1).reverse().map(a => (
                <li key={a.id}><BandChip band={a.result.band} size="sm" /> <span>{a.text}</span> <span className="wr-muted-sm">{fmtDt(a.createdAt)}</span></li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </div>
  )
}

function SentenceResult({ attempt, onUse, onNext, nextLabel }) {
  const r = attempt.result
  const errors = r.errors || []
  return (
    <div className="wr-result">
      <div className="wr-result-head">
        <BandChip band={r.band} />
        <div>
          <div className="wr-result-title">Band ước tính cho câu này</div>
          <div className="wr-result-verdict">{r.verdict}</div>
        </div>
      </div>

      {r.repeated && <div className="wr-note">Câu này giống hệt lần bạn đã nộp trước đó nên giữ nguyên kết quả chấm cũ.</div>}
      {r.changeNote && <div className="wr-note"><b>So với lần trước:</b> {r.changeNote}</div>}

      {r.checks && (
        <div className="wr-checks">
          {RUBRIC.map(([k, label, max0, desc]) => { const max = k === 'range' && isOldRubric(r) ? 3 : max0; return (
            <div key={k} className="wr-check" title={desc}>
              <span className="wr-check-label">{label}</span>
              <span className="wr-check-dots">
                {Array.from({ length: max }, (_, i) => <i key={i} className={i < (r.checks[k] ?? 0) ? 'on' : ''} />)}
              </span>
              <span className="wr-check-val">{r.checks[k] ?? 0}/{max}</span>
            </div>
          ) })}
          <div className="wr-check-formula">
            Band = {isOldRubric(r) ? 4 : 3} + ½ × (Chính xác + Đúng yêu cầu) + Độ đa dạng{errors.length > 0 ? ' − lỗi (0.5 lỗi nhỏ, 1 lỗi nặng' + (isOldRubric(r) ? '' : ', trừ tối đa 1.5') + ')' : ''}
          </div>
        </div>
      )}

      <div className="wr-result-block">
        <h4>Câu của bạn {errors.length > 0 && <span className="wr-muted-sm">— bấm vào chỗ tô màu để xem lỗi</span>}</h4>
        <AnnotatedEssay text={attempt.text} corrections={errors} editable={false} canEdit={false} />
      </div>

      {errors.length > 0 ? (
        <div className="wr-result-block">
          <h4>Lỗi cần sửa ({errors.length})</h4>
          <ul className="wr-errors">
            {errors.map((e, i) => (
              <li key={i} className={`wr-err wr-err--${e.type}`}>
                <span className="wr-err-type">{ANNOT_TYPES[e.type] || e.type}{e.severity === 'major' && <em>nặng</em>}</span>
                <span className="wr-err-change"><s>{e.error}</s> {I.arrow(12)} <b>{e.fix}</b></span>
                <span className="wr-err-explain">{e.explain}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <div className="wr-ok">{I.check(15)} Không phát hiện lỗi ngữ pháp hay từ vựng.</div>
      )}

      {r.suggestions?.length > 0 && (
        <div className="wr-result-block">
          <h4>Gợi ý diễn đạt <span className="wr-muted-sm">— không phải lỗi, không trừ điểm</span></h4>
          <ul className="wr-suggests">
            {r.suggestions.map((x, i) => (
              <li key={i}>
                <span className="wr-err-change">{x.original && <><span className="wr-sug-old">{x.original}</span> {I.arrow(12)} </>}<b>{x.better}</b></span>
                {x.explain && <span className="wr-err-explain">{x.explain}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {r.dataCheck && <div className="wr-result-block wr-datacheck"><h4>Kiểm tra số liệu</h4><p>{r.dataCheck}</p></div>}

      {r.corrected && r.corrected.trim() !== attempt.text.trim() && (
        <div className="wr-result-block wr-sample">
          <h4>Câu đã sửa lỗi</h4>
          <p>{r.corrected}</p>
          <button className="wr-link-btn" onClick={() => onUse(r.corrected)}>{I.copy(13)} Chép vào ô viết để chỉnh tiếp</button>
        </div>
      )}
      {r.upgraded && (
        <div className="wr-result-block wr-sample wr-sample--gold">
          <h4>Phiên bản Band 7.5 – 8</h4>
          <p>{r.upgraded}</p>
        </div>
      )}
      {r.tips?.length > 0 && (
        <div className="wr-result-block">
          <h4>Mẹo cải thiện</h4>
          <ul className="wr-tips">{r.tips.map((t, i) => <li key={i}>{t}</li>)}</ul>
        </div>
      )}

      <div className="wr-result-foot">
        <span className="wr-muted-sm">Chấm bởi {attempt.model} · {fmtDt(attempt.createdAt)}</span>
        <button className="wr-btn wr-btn--ghost" onClick={onNext}>{nextLabel} {I.arrow(14)}</button>
      </div>
    </div>
  )
}

/* ─── Chế độ viết cả bài ─── */

function EssayMode({ prompt, draft, setDraft, essays, busy, setBusy, onAttempt, onRebuild }) {
  const [error, setError] = useState('')
  const [shownId, setShownId] = useState(essays[0]?.id ?? null)
  const min = TASK_META[prompt.task].minWords
  const words = countWords(draft)
  const shown = essays.find(e => e.id === shownId) || essays[0]

  const submit = async () => {
    if (busy) return
    setBusy(true); setError('')
    try {
      const a = await ws.gradeEssay(prompt.id, draft.trim())
      onAttempt(a)
      setShownId(a.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="wr-essay">
      <div className="wr-compose wr-compose--essay">
        <div className="wr-compose-top">
          <span>Bài viết đã được ghép sẵn từ các câu bạn luyện — viết thêm, nối ý, chỉnh lại cho liền mạch.</span>
          <button className="wr-link-btn" disabled={busy} onClick={() => { if (!draft.trim() || window.confirm('Thay nội dung hiện tại bằng các câu đã luyện?')) onRebuild() }}>
            Ghép lại từ các câu đã luyện
          </button>
        </div>
        <textarea value={draft} rows={14} disabled={busy} onChange={e => setDraft(e.target.value)}
          placeholder="Viết bài hoàn chỉnh ở đây…" />
        <div className="wr-compose-bar">
          <span className={`wr-words ${words >= min ? 'ok' : ''}`}>{words} / {min} từ</span>
          <button className="wr-btn wr-btn--primary" disabled={busy || words < 20} onClick={submit}>
            {busy ? <><Spinner /> AI đang chấm cả bài…</> : 'Chấm cả bài'}
          </button>
        </div>
        {error && <div className="wr-error">{error}</div>}
      </div>

      {shown && <EssayResult attempt={shown} />}

      {essays.length > 1 && (
        <div className="wr-essay-history">
          <h4>Các lần chấm</h4>
          {essays.map(e => (
            <button key={e.id} className={`wr-essay-pill ${e.id === shown?.id ? 'active' : ''}`} onClick={() => setShownId(e.id)}>
              <BandChip band={e.result.overallBand} size="sm" /> {fmtDt(e.createdAt)}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function EssayResult({ attempt }) {
  const g = attempt.result
  return (
    <div className="wr-result">
      <div className="wr-result-head">
        <BandChip band={g.overallBand} size="lg" />
        <div>
          <div className="wr-result-title">Overall band · {g.wordCount} từ</div>
          <div className="wr-muted-sm">Chấm bởi {attempt.model} · {fmtDt(attempt.createdAt)}</div>
        </div>
      </div>
      <div className="wr-criteria">
        {CRITERIA_META(g.criterionLabel).map(([key, label]) => (
          <div key={key} className="wr-criterion">
            <div className="wr-criterion-head"><span>{label}</span><BandChip band={g.criteria?.[key]?.band} size="sm" /></div>
            <p>{g.criteria?.[key]?.comment}</p>
          </div>
        ))}
      </div>
      {g.feedback && <div className="wr-result-block"><h4>Nhận xét</h4><p>{g.feedback}</p></div>}
      <div className="wr-two-col">
        {g.strengths?.length > 0 && <div className="wr-result-block wr-good"><h4>Điểm mạnh</h4><ul>{g.strengths.map((s, i) => <li key={i}>{s}</li>)}</ul></div>}
        {g.improvements?.length > 0 && <div className="wr-result-block wr-warn"><h4>Cần cải thiện</h4><ul>{g.improvements.map((s, i) => <li key={i}>{s}</li>)}</ul></div>}
      </div>
      <div className="wr-result-block">
        <h4>Bài làm — bấm vào chỗ tô màu để xem lỗi</h4>
        <AnnotatedEssay text={g.essayText} corrections={g.corrections || []} editable={false} canEdit={false} />
      </div>
    </div>
  )
}
