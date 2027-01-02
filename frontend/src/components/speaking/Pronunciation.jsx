import { useEffect, useRef, useState } from 'react'
import * as ss from '../../store/speakingStore.js'
import { blockReload } from '../../realtime/reloadGuard.js'
import Recorder from './Recorder.jsx'
import { AudioButton } from './AnswerResult.jsx'

// Luyện phát âm (pronunciation_practice.py + pron_engine.py). Chấm theo ÂM VỊ bằng model nhận âm vị IPA:
// model không biết từ nào "đúng" nên nghe ra đúng âm người học phát (khác Whisper, vốn tự sửa về từ đúng).
//  pairs  — nghe chọn + nói cặp từ dễ nhầm      ending — trắc nghiệm đuôi -s/-ed + đọc, soi âm cuối
//  stress — bấm âm tiết nhấn + nói (ước lượng)  shadow — nhại câu mẫu, so tốc độ

export const PRON_MODES = {
  pairs: { title: 'Cặp âm dễ nhầm', short: 'Cặp âm' },
  ending: { title: 'Âm cuối, -s và -ed', short: 'Âm cuối' },
  stress: { title: 'Trọng âm từ', short: 'Trọng âm' },
  shadow: { title: 'Nhại câu (shadowing)', short: 'Nhại câu' },
}

const cls = sc => (sc >= 85 ? 'ok' : sc >= 61 ? 'mid' : 'bad')
const byTime = list => [...list].sort((a, b) => (a.createdAt || '').localeCompare(b.createdAt || '') || a.id - b.id)

export default function Pronunciation({ set, onChange }) {
  const mode = set.data.mode
  if (mode === 'pairs') return <Tabs tabs={[['quiz', '1. Nghe chọn'], ['speak', '2. Tự nói']]} render={t => t === 'quiz' ? <PairQuiz set={set} onChange={onChange} /> : <SpeakList set={set} onChange={onChange} />} />
  if (mode === 'ending') return <Tabs tabs={[['quiz', '1. Cách đọc đuôi'], ['speak', '2. Đọc cụm từ & câu']]} render={t => t === 'quiz' ? <EndingQuiz set={set} onChange={onChange} /> : <SpeakList set={set} onChange={onChange} />} />
  return <SpeakList set={set} onChange={onChange} />
}

function Tabs({ tabs, render }) {
  const [t, setT] = useState(tabs[0][0])
  return (
    <>
      <div className="sp-tabs">
        {tabs.map(([k, l]) => <button key={k} className={`sp-tab${t === k ? ' on' : ''}`} onClick={() => setT(k)}>{l}</button>)}
      </div>
      {render(t)}
    </>
  )
}

// Phát audio mẫu (cần đăng nhập → tải blob), có tốc độ chậm 0.8×
function ModelPlay({ setId, qId, label = 'Nghe mẫu', slow = false, autoPlay = false, small = false }) {
  const [url, setUrl] = useState(null)
  const [playing, setPlaying] = useState(false)
  const [err, setErr] = useState('')
  const a = useRef(null)
  useEffect(() => {
    let alive = true, made = null
    setUrl(null)
    ss.fetchQuestionAudio(setId, qId).then(u => {
      made = u
      if (!alive) return URL.revokeObjectURL(u)
      const au = new Audio(u)
      au.onplay = () => setPlaying(true)
      au.onpause = au.onended = () => setPlaying(false)
      a.current = au
      setUrl(u)
      if (autoPlay) au.play().catch(() => {})
    }).catch(e => alive && setErr(e.message))
    return () => { alive = false; a.current?.pause(); a.current = null; if (made) URL.revokeObjectURL(made) }
  }, [setId, qId])   // eslint-disable-line react-hooks/exhaustive-deps
  const play = rate => {
    const au = a.current
    if (!au) return
    if (playing) { au.pause(); return }
    au.playbackRate = rate
    au.preservesPitch = true
    au.currentTime = 0
    au.play().catch(e => setErr(e.message))
  }
  return (
    <span className="pr-play">
      <button type="button" className={`sp-chip-btn${small ? ' pr-sm' : ''}`} disabled={!url} onClick={() => play(1)}>
        {!url ? <span className="wr-spinner" /> : playing ? '❚❚' : '▶'} {label}
      </button>
      {slow && <button type="button" className="sp-chip-btn pr-sm" disabled={!url} onClick={() => play(0.75)}>🐢 Chậm</button>}
      {err && <small className="sp-err-sm">{err}</small>}
    </span>
  )
}

// Một từ đã chấm: tô màu theo điểm, bấm để xem từng âm (chuẩn → máy nghe thấy) và mẹo sửa
export function PhonemeWord({ w, open, onToggle }) {
  const bad = w.phones.some(p => p.lvl === 'bad')
  const minor = w.phones.some(p => p.lvl === 'minor')
  return (
    <span className="pr-wordwrap">
      <button type="button" className={`pr-word ${bad ? 'bad' : minor ? 'mid' : 'ok'}${open ? ' open' : ''}`} onClick={onToggle}>{w.w}</button>
      {open && (
        <span className="pr-pop" onClick={e => e.stopPropagation()}>
          <span className="pr-pop-head"><b>{w.w}</b> <span className="pr-ipa">{w.ipa}</span> <span className={`pr-score ${cls(w.score)}`}>{w.score}</span></span>
          <span className="pr-phones">
            {w.phones.map((p, i) => (
              <span key={i} className={`pr-ph ${p.lvl}${p.focus ? ' focus' : ''}`} title={p.lvl === 'ok' ? 'Đúng' : p.lvl === 'minor' ? 'Hơi lệch' : 'Sai'}>
                <b>{p.p}</b>
                {p.lvl !== 'ok' && <small>{p.st === 'del' ? 'mất' : p.got ? `→ ${p.got}` : 'yếu'}</small>}
              </span>
            ))}
          </span>
          {w.issues.filter(x => x.tip).map((x, i) => (
            <span key={i} className={`pr-tip ${x.level}`}><b>{x.label}</b> {x.tip}</span>
          ))}
        </span>
      )}
    </span>
  )
}

function Sentence({ m }) {
  const [open, setOpen] = useState(null)
  return (
    <p className="pr-sentence" onClick={() => setOpen(null)}>
      {m.words.map((w, i) => (
        <span key={i} onClick={e => e.stopPropagation()}>
          <PhonemeWord w={w} open={open === i} onToggle={() => setOpen(open === i ? null : i)} />{' '}
        </span>
      ))}
    </p>
  )
}

function IssueList({ m }) {
  const bad = m.issues.filter(x => x.level === 'bad')
  const minor = m.issues.filter(x => x.level === 'minor')
  if (!bad.length && !minor.length) return <p className="pr-good-msg">Máy nghe rõ tất cả các âm. Tốt lắm!</p>
  // Nói khác hẳn câu mẫu (hoặc quá nhỏ / ồn): liệt kê từng âm "sai" không giúp gì
  const badWords = m.words.filter(w => w.phones.some(p => p.lvl === 'bad')).length
  if (m.words.length >= 3 && badWords / m.words.length > 0.6 && m.score < 45) {
    return <div className="sp-warn">Máy nghe được rất ít âm khớp với câu mẫu — có thể bạn đọc khác câu, nói quá nhỏ hoặc
      micro bắt tiếng ồn. Nghe mẫu rồi đọc đúng câu, gần micro hơn.</div>
  }
  // gộp lỗi giống nhau (cùng nhãn) để mẹo không lặp lại; chỉ hiện các nhóm hay gặp nhất
  const groups = {}
  bad.forEach(x => { (groups[x.label] ||= { ...x, words: [] }).words.push(x.word) })
  const all = Object.values(groups).sort((a, b) => b.words.length - a.words.length || !!b.tip - !!a.tip)
  const top = all.slice(0, 6)
  return (
    <div className="pr-issues">
      {all.length > top.length && <p className="wr-muted-sm">Hiện {top.length}/{all.length} nhóm lỗi hay gặp nhất — sửa các lỗi này trước.</p>}
      {top.map((g, i) => (
        <div key={i} className="pr-issue"><b>{g.label}</b> <span className="pr-issue-w">{[...new Set(g.words)].join(', ')}</span>{g.tip && <small>{g.tip}</small>}</div>
      ))}
      {minor.length > 0 && <p className="wr-muted-sm">+ {minor.length} âm hơi lệch (màu vàng) — bấm vào từ để xem.</p>}
    </div>
  )
}

// ─── Nói từng mục (dùng cho cả 4 dạng) ──────────────────────────────────────

function SpeakList({ set, onChange }) {
  const qs = set.data.questions
  const mode = set.data.mode
  const [idx, setIdx] = useState(() => Math.max(0, qs.findIndex(q => !set.answers.some(a => a.qId === q.id))))
  const q = qs[idx]
  const tries = byTime(set.answers.filter(a => a.qId === q.id && a.result))
  const [shown, setShown] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [recKey, setRecKey] = useState(0)
  const [pick, setPick] = useState({})            // trọng âm: qId → âm tiết người học chọn
  const [hide, setHide] = useState(false)         // nhại câu: ẩn chữ, chỉ nghe
  const cur = tries.find(a => a.id === shown) || tries[tries.length - 1]

  useEffect(() => { setShown(null); setError('') }, [q.id])
  useEffect(() => (busy ? blockReload('pron-grade') : undefined), [busy])

  const submit = async (blob, silences, _el, wav) => {
    setBusy(true); setError('')
    try {
      const a = await ss.submitAnswer(set.id, q.id, blob, silences, wav)
      await onChange()
      setShown(a.id)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false); setRecKey(k => k + 1)
    }
  }
  const stressPicked = mode === 'stress' ? pick[q.id] : undefined

  return (
    <div className="sp-drill">
      <nav className="sp-qnav">
        {qs.map((x, i) => {
          const last = byTime(set.answers.filter(a => a.qId === x.id && a.result)).at(-1)
          return (
            <button key={x.id} className={`sp-qdot${i === idx ? ' on' : ''}${last ? ' done' : ''}`} disabled={busy} onClick={() => setIdx(i)}>
              {mode === 'pairs' ? x.text : i + 1}{last && <small className={`pr-dot-${cls(last.result.score)}`}>{last.result.score}</small>}
            </button>
          )
        })}
      </nav>

      <section className="sp-qcard">
        {mode === 'pairs' && (
          <div className="sp-qmeta">Âm đang luyện: <b className="pr-target">/{q.focus[0]}/</b> · từ đối: {q.other}</div>
        )}
        {mode === 'stress' ? (
          <StressPick q={q} picked={stressPicked} onPick={i => setPick(p => ({ ...p, [q.id]: i }))} />
        ) : (
          <>
            {!(mode === 'shadow' && hide) && <h2 className={`sp-qtext${mode === 'pairs' ? ' pr-big' : ''}`}>{q.text}</h2>}
            {mode === 'shadow' && hide && <h2 className="sp-qtext pr-hidden">Nghe rồi nói lại — chữ đang ẩn</h2>}
            <div className="pr-ipa-line">{q.ipa}</div>
          </>
        )}
        {(mode !== 'stress' || stressPicked != null) && (
          <div className="sp-row">
            <ModelPlay key={q.id} setId={set.id} qId={q.id} slow={mode !== 'pairs'} autoPlay={mode === 'shadow' || (mode === 'stress' && stressPicked != null)} />
            {mode === 'shadow' && (
              <label className="sp-check"><input type="checkbox" checked={hide} onChange={e => setHide(e.target.checked)} /> Ẩn chữ (nhại thật sự)</label>
            )}
          </div>
        )}
        {(mode !== 'stress' || stressPicked != null) && (busy ? (
          <div className="sp-grading"><span className="wr-spinner" /> Đang nghe từng âm…</div>
        ) : (
          <Recorder key={`${q.id}-${recKey}`} limit={q.limit} pcm16k label={tries.length ? 'Nói lại' : 'Bắt đầu nói'} onDone={submit} />
        ))}
        {error && <div className="wr-error">{error}</div>}
      </section>

      {cur && (
        <section className="sp-qcard sp-result">
          {tries.length > 1 && (
            <div className="sp-tries">
              {tries.map((a, i) => {
                const d = i ? a.result.score - tries[i - 1].result.score : 0
                return (
                  <button key={a.id} className={`sp-attempt${cur.id === a.id ? ' on' : ''}`} onClick={() => setShown(a.id)}>
                    <small>Lần {i + 1}</small><span className={`pr-score ${cls(a.result.score)}`}>{a.result.score}</span>
                    {d !== 0 && <span className={d > 0 ? 'sp-up' : 'sp-down'}>{d > 0 ? '▲' : '▼'}{Math.abs(d)}</span>}
                  </button>
                )
              })}
            </div>
          )}
          <Result set={set} q={q} a={cur} />
        </section>
      )}

      <div className="sp-row sp-row--end">
        {idx > 0 && <button className="wr-btn wr-btn--ghost" disabled={busy} onClick={() => setIdx(idx - 1)}>← Trước</button>}
        {idx < qs.length - 1 && <button className="wr-btn wr-btn--primary" disabled={busy} onClick={() => setIdx(idx + 1)}>Tiếp →</button>}
      </div>
    </div>
  )
}

function Result({ set, q, a }) {
  const r = a.result
  const m = a.metrics
  const mode = set.data.mode
  return (
    <>
      <div className="pr-res-head">
        <span className={`pr-bigscore ${cls(r.score)}`}>{r.score}<small>/100</small></span>
        <div className="pr-verdict">
          {mode === 'pairs' && (
            r.target === 'ok' ? <b className="ok">Đúng âm /{q.focus[0]}/ ✓</b>
              : r.heardOther ? <b className="bad">Máy nghe thành “{q.other}”</b>
                : r.target === 'minor' ? <b className="mid">Âm /{q.focus[0]}/ gần đúng — phát rõ hơn chút</b>
                  : <b className="bad">Âm /{q.focus[0]}/ chưa đúng</b>
          )}
          {mode === 'stress' && (
            r.stressConfident == null ? null
              : !r.stressConfident ? <b className="mid">Máy chưa chắc bạn nhấn âm tiết nào — nghe lại mẫu và tự so</b>
                : r.stressOk ? <b className="ok">Nhấn đúng âm tiết “{q.syll[q.stress]}” ✓</b>
                  : <b className="bad">Có vẻ bạn nhấn “{q.syll[r.stressGot]}” — đúng là “{q.syll[q.stress]}”</b>
          )}
          {mode === 'shadow' && r.wpm && (
            <span>Tốc độ của bạn <b>{r.wpm}</b> từ/phút · mẫu <b>{r.modelWpm}</b>
              {' '}<b className={r.pace < 0.8 ? 'mid' : r.pace > 1.25 ? 'mid' : 'ok'}>
                {r.pace < 0.8 ? '(chậm hơn nhiều — nói liền các từ hơn)' : r.pace > 1.25 ? '(nhanh hơn mẫu — nói rõ từng âm)' : '(nhịp gần giống mẫu ✓)'}
              </b></span>
          )}
          <span className="wr-muted-sm">Bấm vào từng từ để xem âm nào sai. Xanh = đúng, vàng = hơi lệch, đỏ = sai.</span>
        </div>
        <AudioButton load={() => ss.fetchAnswerAudio(set.id, a.id)} label="Nghe lại giọng mình" />
      </div>
      <Sentence m={m} />
      <IssueList m={m} />
      <p className="sp-note">Chấm bằng model nhận âm vị (IPA) theo chuẩn giọng Mỹ; biến thể giọng Anh (không cong lưỡi /r/)
        được chấp nhận. Máy nghe qua micro nên có thể nhầm khi ồn — nói gần micro, ở nơi yên tĩnh.</p>
    </>
  )
}

function StressPick({ q, picked, onPick }) {
  return (
    <div className="pr-stress">
      <div className="sp-qmeta">Bấm vào âm tiết được nhấn mạnh nhất</div>
      <div className="pr-sylls">
        {q.syll.map((s, i) => {
          const state = picked == null ? '' : i === q.stress ? ' right' : i === picked ? ' wrong' : ''
          return (
            <button key={i} type="button" className={`pr-syll${state}`} disabled={picked != null} onClick={() => onPick(i)}>
              {picked != null && i === q.stress ? s.toUpperCase() : s}
            </button>
          )
        })}
      </div>
      {picked != null && (
        <div className={picked === q.stress ? 'pr-good-msg' : 'sp-warn'}>
          {picked === q.stress ? 'Chính xác! ' : `Chưa đúng — trọng âm ở “${q.syll[q.stress]}”. `}
          <span className="pr-ipa">{q.ipa}</span> — giờ nghe mẫu rồi tự nói, nhấn mạnh (to, dài, cao hơn) âm tiết IN HOA.
        </div>
      )}
    </div>
  )
}

// ─── Bài nghe chọn (cặp âm) ──────────────────────────────────────────────────

function Summary({ res, total, onAgain, hint }) {
  return (
    <section className="sp-qcard pr-quiz-done">
      <span className={`pr-bigscore ${res.correct / total >= 0.8 ? 'ok' : res.correct / total >= 0.5 ? 'mid' : 'bad'}`}>{res.correct}<small>/{total}</small></span>
      <p>{res.correct === total ? 'Rất tốt!' : hint}</p>
      <button className="wr-btn wr-btn--primary" onClick={onAgain}>Làm lại</button>
    </section>
  )
}

function useQuiz(set, onChange, total) {
  const saved = set.result?.quiz
  const [i, setI] = useState(saved ? total : 0)
  const [picks, setPicks] = useState(saved?.picks || [])
  const [err, setErr] = useState('')
  const answer = async (val, correct) => {
    const next = [...picks, val]
    setPicks(next)
    if (next.length === total) {
      const n = next.filter((v, k) => correct(k, v)).length
      try { await ss.savePronQuiz(set.id, n, total, next); await onChange() } catch (e) { setErr(e.message) }
    }
  }
  const again = () => { setPicks([]); setI(0) }
  return { i, setI, picks, answer, again, err }
}

function PairQuiz({ set, onChange }) {
  const d = set.data
  const quiz = d.quiz
  const isRight = (k, v) => v === quiz[k].say
  const { i, setI, picks, answer, again, err } = useQuiz(set, onChange, quiz.length)
  const done = picks.length === quiz.length
  if (done && i >= quiz.length) {
    const correct = picks.filter((v, k) => isRight(k, v)).length
    return (
      <>
        <Summary res={{ correct }} total={quiz.length} onAgain={again} hint="Nghe lại các câu sai ở dưới, chú ý khác biệt giữa hai âm." />
        <section className="sp-review">
          {quiz.map((it, k) => {
            const [a, b] = d.pairs[it.pair]
            const ok = isRight(k, picks[k])
            return (
              <div key={it.id} className="sp-rx-item pr-quiz-row">
                <span className={`sp-verdict ${ok ? 'ok' : 'wrong'}`}>{ok ? 'Đúng' : 'Sai'}</span>
                <span>Máy đọc <b>{it.say === 'a' ? a : b}</b>{!ok && <> — bạn chọn {picks[k] === 'a' ? a : b}</>}</span>
                <ModelPlay setId={set.id} qId={it.id} label="Nghe lại" small />
              </div>
            )
          })}
        </section>
        {err && <div className="wr-error">{err}</div>}
      </>
    )
  }
  const it = quiz[i]
  const [a, b] = d.pairs[it.pair]
  const chosen = picks[i]
  return (
    <section className="sp-qcard">
      <div className="sp-progress"><span style={{ width: `${(i / quiz.length) * 100}%` }} /></div>
      <div className="sp-qmeta">Câu {i + 1}/{quiz.length} · {d.label} · nghe và chọn từ bạn nghe thấy</div>
      <ModelPlay key={it.id} setId={set.id} qId={it.id} autoPlay label="Nghe lại" />
      <div className="pr-choices">
        {[['a', a, d.a], ['b', b, d.b]].map(([k, w, ph]) => (
          <button key={k} type="button" disabled={chosen != null}
            className={`pr-choice${chosen == null ? '' : k === it.say ? ' right' : k === chosen ? ' wrong' : ''}`}
            onClick={() => answer(k, isRight)}>
            <b>{w}</b><small>/{ph}/</small>
          </button>
        ))}
      </div>
      {chosen != null && (
        <div className="sp-row sp-row--end">
          <button className="wr-btn wr-btn--primary" onClick={() => setI(i + 1)}>{i + 1 < quiz.length ? 'Câu tiếp →' : 'Xem kết quả'}</button>
        </div>
      )}
    </section>
  )
}

// ─── Trắc nghiệm cách đọc đuôi -s / -ed ─────────────────────────────────────

const END_OPTS = { ed: ['t', 'd', 'ɪd'], s: ['s', 'z', 'ɪz'] }
const END_RULE = {
  ed: 'Đuôi -ed: /ɪd/ sau t, d · /t/ sau âm vô thanh (p, k, f, s, ʃ, tʃ, θ) · /d/ sau các âm còn lại (hữu thanh, nguyên âm).',
  s: 'Đuôi -s: /ɪz/ sau s, z, ʃ, ʒ, tʃ, dʒ · /s/ sau âm vô thanh (p, t, k, f, θ) · /z/ sau các âm còn lại.',
}

function EndingQuiz({ set, onChange }) {
  const quiz = set.data.quiz
  const isRight = (k, v) => v === quiz[k].answer
  const { i, setI, picks, answer, again, err } = useQuiz(set, onChange, quiz.length)
  const done = picks.length === quiz.length
  if (done && i >= quiz.length) {
    const correct = picks.filter((v, k) => isRight(k, v)).length
    return (
      <>
        <Summary res={{ correct }} total={quiz.length} onAgain={again} hint="Xem lại quy tắc bên dưới và nghe lại các từ chọn sai." />
        <section className="sp-qcard">
          <p className="pr-rule">{END_RULE.ed}</p><p className="pr-rule">{END_RULE.s}</p>
        </section>
        <section className="sp-review">
          {quiz.map((it, k) => (
            <div key={it.id} className="sp-rx-item pr-quiz-row">
              <span className={`sp-verdict ${isRight(k, picks[k]) ? 'ok' : 'wrong'}`}>{isRight(k, picks[k]) ? 'Đúng' : 'Sai'}</span>
              <span><b>{it.word}</b> → /{it.answer}/{!isRight(k, picks[k]) && <> (bạn chọn /{picks[k]}/)</>}</span>
              <ModelPlay setId={set.id} qId={it.id} label="Nghe" small />
            </div>
          ))}
        </section>
        {err && <div className="wr-error">{err}</div>}
      </>
    )
  }
  const it = quiz[i]
  const chosen = picks[i]
  return (
    <section className="sp-qcard">
      <div className="sp-progress"><span style={{ width: `${(i / quiz.length) * 100}%` }} /></div>
      <div className="sp-qmeta">Câu {i + 1}/{quiz.length} · đuôi {it.type === 'ed' ? '-ed' : '-s'} đọc là?</div>
      <h2 className="sp-qtext pr-big">{it.word}</h2>
      <div className="pr-choices">
        {END_OPTS[it.type].map(o => (
          <button key={o} type="button" disabled={chosen != null}
            className={`pr-choice${chosen == null ? '' : o === it.answer ? ' right' : o === chosen ? ' wrong' : ''}`}
            onClick={() => answer(o, isRight)}><b>/{o}/</b></button>
        ))}
      </div>
      {chosen != null && (
        <>
          <div className="sp-row"><ModelPlay key={it.id} setId={set.id} qId={it.id} autoPlay label="Nghe cách đọc" /></div>
          <p className="pr-rule">{END_RULE[it.type]}</p>
          <div className="sp-row sp-row--end">
            <button className="wr-btn wr-btn--primary" onClick={() => setI(i + 1)}>{i + 1 < quiz.length ? 'Câu tiếp →' : 'Xem kết quả'}</button>
          </div>
        </>
      )}
    </section>
  )
}

// ─── "Âm bạn hay sai" (trang chính) ──────────────────────────────────────────

export function WeakSounds({ stats, onPractice, busy }) {
  if (!stats || !stats.top?.length) return null
  return (
    <section className="sp-card pr-weak">
      <h3>Âm bạn hay sai <small>(30 ngày qua, {stats.attempts} lần nói)</small></h3>
      <div className="pr-weak-list">
        {stats.top.map(t => (
          <div key={t.phone} className="pr-weak-item">
            <b>{t.label}</b><span className="pr-weak-n">{t.count} lần</span>
            <small>{t.words.join(', ')}</small>
            {(t.contrast || t.mode) && (
              <button className="sp-chip-btn pr-sm" disabled={!!busy}
                onClick={() => onPractice(t.contrast ? { mode: 'pairs', contrast: t.contrast } : { mode: t.mode })}>Luyện âm này</button>
            )}
          </div>
        ))}
      </div>
    </section>
  )
}
