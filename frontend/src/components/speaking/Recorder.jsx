import { useEffect, useRef, useState } from 'react'

// Ghi âm câu trả lời bằng MediaRecorder + đồng hồ + thanh âm lượng. Dừng tay hoặc tự dừng ở `limit` giây.
// Sau khi dừng: giải mã bản ghi bằng Web Audio để đo các ĐOẠN LẶNG (theo âm lượng) — server dùng để
// đếm chỗ ngắt chính xác hơn so với chỉ dựa vào timestamp của Whisper. Đo lỗi thì gửi [] (server tự ước lượng).

const MIME = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']
export const fmtSec = s => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` }

export async function measureSilences(blob) {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext
    const ctx = new Ctx()
    const buf = await ctx.decodeAudioData(await blob.arrayBuffer())
    ctx.close()
    const data = buf.getChannelData(0)
    const hop = Math.round(buf.sampleRate * 0.05)            // khung 50 ms
    const rms = []
    for (let i = 0; i + hop <= data.length; i += hop) {
      let s = 0
      for (let j = i; j < i + hop; j++) s += data[j] * data[j]
      rms.push(Math.sqrt(s / hop))
    }
    if (rms.length < 10) return { silences: [], duration: buf.duration }
    const sorted = [...rms].sort((a, b) => a - b)
    const floor = sorted[Math.floor(sorted.length * 0.1)]
    const peak = sorted[Math.floor(sorted.length * 0.95)]
    const thr = Math.max(floor * 2.5, floor + (peak - floor) * 0.12, 0.004)
    const out = []
    let start = null
    rms.forEach((v, k) => {
      if (v < thr) { if (start == null) start = k }
      else if (start != null) { if (k - start >= 6) out.push([start * 0.05, k * 0.05]); start = null }
    })
    if (start != null && rms.length - start >= 6) out.push([start * 0.05, rms.length * 0.05])
    return { silences: out.map(([a, b]) => [+a.toFixed(2), +b.toFixed(2)]), duration: buf.duration }
  } catch {
    return { silences: [], duration: 0 }
  }
}

// WAV 16 kHz mono 16-bit cho bộ chấm phát âm (server không có ffmpeg để giải mã webm/opus).
export async function toWav16k(blob) {
  const Ctx = window.AudioContext || window.webkitAudioContext
  const ctx = new Ctx()
  const buf = await ctx.decodeAudioData(await blob.arrayBuffer())
  ctx.close()
  const n = Math.max(1, Math.ceil(buf.duration * 16000))
  const off = new OfflineAudioContext(1, n, 16000)
  const src = off.createBufferSource()
  src.buffer = buf
  src.connect(off.destination)
  src.start()
  const data = (await off.startRendering()).getChannelData(0)
  const out = new DataView(new ArrayBuffer(44 + data.length * 2))
  const str = (o, t) => { for (let i = 0; i < t.length; i++) out.setUint8(o + i, t.charCodeAt(i)) }
  str(0, 'RIFF'); out.setUint32(4, 36 + data.length * 2, true); str(8, 'WAVE'); str(12, 'fmt ')
  out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true)
  out.setUint32(24, 16000, true); out.setUint32(28, 32000, true); out.setUint16(32, 2, true); out.setUint16(34, 16, true)
  str(36, 'data'); out.setUint32(40, data.length * 2, true)
  for (let i = 0; i < data.length; i++) out.setInt16(44 + i * 2, Math.max(-1, Math.min(1, data[i])) * 0x7fff, true)
  return new Blob([out], { type: 'audio/wav' })
}

export default function Recorder({ limit = 60, autoStart = false, disabled = false, minHint = 0, onDone, onStart, pcm16k = false, label = 'Bắt đầu nói' }) {
  const [state, setState] = useState('idle')        // idle | rec | busy
  const [sec, setSec] = useState(0)
  const [level, setLevel] = useState(0)
  const [error, setError] = useState('')
  const r = useRef({})
  const gen = useRef(0)          // StrictMode / bấm 2 lần: chỉ lần start mới nhất được giữ micro

  const cleanup = () => {
    const x = r.current
    clearInterval(x.timer); cancelAnimationFrame(x.raf)
    x.stream?.getTracks().forEach(t => t.stop())
    x.ctx?.close().catch(() => {})
    r.current = {}
  }
  useEffect(() => () => { gen.current++; cleanup() }, [])

  const start = async () => {
    setError('')
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      setError('Trình duyệt không hỗ trợ ghi âm — hãy dùng Chrome, Edge hoặc Safari mới.'); return
    }
    const my = ++gen.current
    let stream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      if (my !== gen.current) { stream.getTracks().forEach(t => t.stop()); return }
    } catch (e) {
      setError(e.name === 'NotAllowedError'
        ? 'Chưa cho phép dùng micro. Bấm biểu tượng ổ khoá trên thanh địa chỉ → cho phép Micro, rồi thử lại.'
        : 'Không mở được micro: ' + e.message)
      return
    }
    const mimeType = MIME.find(m => MediaRecorder.isTypeSupported?.(m)) || ''
    const rec = new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
    const chunks = []
    rec.ondataavailable = e => e.data.size && chunks.push(e.data)
    rec.onstop = async () => {
      if (my !== gen.current) return              // đã rời câu / unmount → bỏ bản ghi, không nộp
      const elapsed = (Date.now() - r.current.t0) / 1000
      cleanup()
      setState('busy')
      const blob = new Blob(chunks, { type: rec.mimeType || mimeType || 'audio/webm' })
      const { silences } = await measureSilences(blob)
      let wav = null
      if (pcm16k) {
        try { wav = await toWav16k(blob) } catch { setError('Trình duyệt không giải mã được bản ghi — thử Chrome hoặc Edge.') }
      }
      setState('idle'); setSec(0); setLevel(0)
      if (pcm16k && !wav) return
      onDone?.(blob, silences, elapsed, wav)
    }
    // thanh âm lượng
    const Ctx = window.AudioContext || window.webkitAudioContext
    const ctx = new Ctx()
    const an = ctx.createAnalyser(); an.fftSize = 512
    ctx.createMediaStreamSource(stream).connect(an)
    const arr = new Uint8Array(an.fftSize)
    const tick = () => {
      an.getByteTimeDomainData(arr)
      let m = 0
      for (const v of arr) m = Math.max(m, Math.abs(v - 128))
      setLevel(m / 128)
      r.current.raf = requestAnimationFrame(tick)
    }
    r.current = { stream, rec, ctx, t0: Date.now() }
    r.current.raf = requestAnimationFrame(tick)
    r.current.timer = setInterval(() => {
      const s = (Date.now() - r.current.t0) / 1000
      setSec(s)
      if (s >= limit && r.current.rec?.state === 'recording') r.current.rec.stop()
    }, 200)
    rec.start(1000)
    setState('rec')
    onStart?.()
  }
  const stop = () => { if (r.current.rec?.state === 'recording') r.current.rec.stop() }

  useEffect(() => { if (autoStart && !disabled) start() }, [])   // eslint-disable-line react-hooks/exhaustive-deps

  const pct = Math.min(100, (sec / limit) * 100)
  return (
    <div className={`sp-rec sp-rec--${state}`}>
      {state === 'rec' ? (
        <>
          <span className="sp-rec-dot" />
          <div className="sp-rec-mid">
            <div className="sp-rec-time">
              <b>{fmtSec(sec)}</b> / {fmtSec(limit)}
              {minHint > 0 && sec < minHint && <small> · nên nói ít nhất {fmtSec(minHint)}</small>}
            </div>
            <div className="sp-rec-bar"><span style={{ width: `${pct}%` }} /></div>
            <div className="sp-rec-level"><span style={{ width: `${Math.min(100, level * 160)}%` }} /></div>
          </div>
          <button className="sp-btn sp-btn--stop" onClick={stop}>■ Xong</button>
        </>
      ) : state === 'busy' ? (
        <div className="sp-rec-mid"><span className="wr-spinner" /> Đang xử lý bản ghi…</div>
      ) : (
        <button className="sp-btn sp-btn--rec" disabled={disabled} onClick={start}>
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><rect x="9" y="2" width="6" height="12" rx="3" /><path d="M5 10a7 7 0 0 0 14 0M12 19v3" /></svg>
          {label}
        </button>
      )}
      {error && <div className="wr-error" style={{ width: '100%' }}>{error}</div>}
    </div>
  )
}
