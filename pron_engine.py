"""Chấm phát âm theo ÂM VỊ — model wav2vec2 nhận âm vị IPA (facebook/wav2vec2-lv-60-espeak-cv-ft),
chuyển ONNX + lượng tử int8, chạy CPU bằng onnxruntime (không cần torch).
Trọng số để ở file external data (phoneme.onnx.data) để onnxruntime mmap thay vì chép vào RAM:
server app chỉ có 2 GB RAM — nạp kiểu thường tốn ~600 MB, mmap chỉ ~50 MB + trang file hệ điều hành thu hồi được.

Vì sao không dùng Whisper: Whisper là model nhận TỪ, có sẵn mô hình ngôn ngữ nên tự "sửa" từ phát âm sai
thành từ đúng (nói "sink" trong câu về suy nghĩ vẫn ra "think"). Model âm vị không biết từ nào là đúng,
chỉ nghe âm — nên nghe ra đúng âm người học phát.

Luồng chấm 1 lần nói (score):
  1. Âm vị chuẩn của câu: espeak-ng (G2P) → chuỗi âm vị, biết âm tiết nào mang trọng âm.
  2. Model → ma trận log-xác suất mỗi khung 20 ms × 392 âm vị.
  3. Forced alignment CTC (Viterbi) chuỗi chuẩn lên ma trận → mỗi âm chuẩn chiếm đoạn khung nào.
     GOP (goodness of pronunciation) = trung bình log p(âm chuẩn) − log p(âm máy thấy khả dĩ nhất) trên đoạn đó.
  4. Giải mã tự do (greedy CTC) → máy nghe thấy những âm gì; căn Levenshtein với chuỗi chuẩn →
     mỗi âm chuẩn: ok | sub (nghe thành âm khác) | del (bị nuốt).
  5. Gộp 3+4 thành điểm 0–100 cho từng âm / từng từ, gắn nhãn lỗi hay gặp của người Việt + mẹo sửa.
  6. Trọng âm (ước lượng): độ nổi của từng nguyên âm = thời lượng + năng lượng + cao độ, so với espeak.

Đầu vào là PCM 16 kHz mono (trình duyệt tự giải mã và resample — server không có ffmpeg).
"""
from __future__ import annotations

import functools
import io
import json
import math
import os
import re
import shutil
import subprocess
import threading
import wave
from pathlib import Path

import numpy as np

SR = 16000
MODEL_DIR = Path(os.environ.get("PRON_MODEL_DIR") or Path(__file__).parent / "models")
MODEL_FILE = MODEL_DIR / "phoneme.onnx"
VOCAB_FILE = MODEL_DIR / "vocab.json"
FRAME = 0.02                       # wav2vec2: 1 khung = 20 ms
MAX_SEC = 30

_lock = threading.Lock()           # 1 lần chạy model tại 1 thời điểm (server 2 nhân, RAM 2 GB)
_sess = None
_vocab: dict | None = None
_inv: dict | None = None


def available() -> bool:
    return MODEL_FILE.is_file() and VOCAB_FILE.is_file() and shutil.which("espeak-ng") is not None


def _load():
    global _sess, _vocab, _inv
    if _sess is None:
        import onnxruntime as ort
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = int(os.environ.get("PRON_THREADS") or 2)
        opt.inter_op_num_threads = 1
        opt.enable_cpu_mem_arena = False            # không giữ vùng nhớ đệm sau mỗi lần chạy
        opt.enable_mem_pattern = False
        opt.add_session_config_entry("session.disable_prepacking", "1")   # prepack = chép thêm 1 bản trọng số
        opt.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL  # tối ưu đồ thị cũng nhân bản trọng số
        _sess = ort.InferenceSession(str(MODEL_FILE), opt, providers=["CPUExecutionProvider"])
        _vocab = json.loads(VOCAB_FILE.read_text(encoding="utf-8"))
        _inv = {v: k for k, v in _vocab.items()}
    return _sess


# ─── Âm vị ───────────────────────────────────────────────────────────────────

VOWELS = set("iɪeɛæaɑɒɔʌəɐɜʊuoɚᵻy")
ZWJ = "\u200d"

# Âm "coi như nhau" khi so chuỗi máy nghe được với chuỗi chuẩn (biến thể giọng, không phải lỗi)
_EQ = [
    {"ə", "ɐ", "ᵻ", "ɪ", "ʌ"}, {"ɹ", "r"}, {"t", "ɾ", "ʔ"}, {"d", "ɾ"}, {"ɚ", "əɹ", "ɜː", "ɜ"},
    {"ɑ", "ɑː", "ɒ", "ɔ"}, {"i", "iː"}, {"ɔ", "ɔː"}, {"ɛ", "e"}, {"u", "uː", "ʊ"}, {"l", "ɫ", "l̩"},
    {"oʊ", "əʊ", "o"}, {"n", "n̩"}, {"i", "ɪ"}, {"æ", "a"},
    # giọng Anh (không cong lưỡi) so với chuẩn Mỹ của espeak
    {"ɛɹ", "ɛ", "ɛə", "eə"}, {"ɔːɹ", "ɔː", "ɔ", "oːɹ"}, {"ɑːɹ", "ɑː"}, {"ɪɹ", "ɪə", "iə"}, {"ʊɹ", "ʊə", "ɔː"},
    {"ɚ", "ə"}, {"aɪɚ", "aɪə"},
]
# phụ âm tắc CUỐI từ đổi thanh (bat → bad): thường do bật hơi nhẹ, coi là "hơi lệch" chứ không phải sai
_FINAL_VOICING = [{"t", "d"}, {"k", "ɡ"}, {"p", "b"}, {"s", "z"}, {"f", "v"}]
_EQMAP: dict = {}
for grp in _EQ:
    for a in grp:
        _EQMAP.setdefault(a, set()).update(grp)


def same(a: str, b: str) -> bool:
    return a == b or b in _EQMAP.get(a, ())


def is_vowel(p: str) -> bool:
    return bool(p) and p[0] in VOWELS


@functools.lru_cache(maxsize=4096)
def _espeak(word: str) -> str:
    out = subprocess.run(["espeak-ng", "-q", "--ipa=3", "-v", "en-us", word], capture_output=True,
                         text=True, timeout=10).stdout
    return " ".join(out.split())


def _units(ipa: str) -> list:
    """'t‍ʃˈe‍ɪnd‍ʒd' → [('tʃ',0), ('eɪ',1), ('n',0), ('dʒ',0), ('d',0)] (1 = âm tiết mang trọng âm chính)."""
    out, stress, i = [], 0, 0
    while i < len(ipa):
        ch = ipa[i]
        if ch == "ˈ":
            stress = 1; i += 1; continue
        if ch == "ˌ":
            stress = 2; i += 1; continue
        if ch in " -_":
            i += 1; continue
        u = ch
        i += 1
        while i < len(ipa) and (ipa[i] in "ːˑ\u0329" or ipa[i] == ZWJ):
            if ipa[i] == ZWJ and i + 1 < len(ipa):
                u += ipa[i + 1]; i += 2
            else:
                u += ipa[i]; i += 1
        out.append([u, 0])
        if stress and is_vowel(u):
            out[-1][1] = stress
            stress = 0
    return [tuple(x) for x in out]


def _fit(units: list) -> list:
    """Ép mỗi âm về đúng token có trong vocab của model (tách ra nếu cần)."""
    _load() if _vocab is None else None
    res = []
    for u, s in units:
        if u in _vocab:
            res.append((u, s)); continue
        base = u.replace("ˑ", "")
        if base in _vocab:
            res.append((base, s)); continue
        # tách từng ký tự (giữ ː đi kèm)
        parts = re.findall(r".ː?", base)
        for k, p in enumerate(parts):
            if p in _vocab:
                res.append((p, s if k == 0 else 0))
    return res


_WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)*")


def words_of(text: str) -> list:
    return _WORD.findall(text)


# Hư từ: khi nói liền câu đọc DẠNG YẾU (a → /ə/, of → /əv/) — espeak đọc từng từ riêng lẻ sẽ cho dạng mạnh.
WEAK = {"a": "ɐ", "an": "ɐn", "the": "ðə", "of": "əv", "to": "tə", "for": "fɚ", "and": "ænd", "or": "ɚ",
        "at": "æt", "from": "fɹʌm", "was": "wʌz", "were": "wɚ", "can": "kæn", "some": "sʌm", "than": "ðæn",
        "that": "ðæt", "as": "æz", "are": "ɑːɹ", "but": "bʌt", "your": "jʊɹ", "you": "juː"}
FUNCTION = set(WEAK) | {"is", "in", "on", "it", "i", "my", "me", "he", "she", "we", "they", "them", "his", "her",
                        "be", "been", "do", "does", "did", "have", "has", "had", "will", "would", "there", "this", "so"}


@functools.lru_cache(maxsize=4096)
def phonemes(word: str, weak: bool = False) -> tuple:
    """Âm vị chuẩn (giọng Mỹ) của 1 từ: tuple (âm, trọng âm 0/1/2). weak: dùng dạng yếu của hư từ (trong câu)."""
    w = word.lower().replace("’", "'")
    if weak and w in WEAK:
        return tuple(_fit(_units(WEAK[w])))
    return tuple(_fit(_units(_espeak(w))))


def ipa(word: str, weak: bool = False) -> str:
    return "/" + "".join(("ˈ" if s == 1 else "ˌ" if s == 2 else "") + p for p, s in phonemes(word, weak)) + "/"


def syllables(word: str) -> list:
    """Chia âm tiết thô theo nguyên âm: trả list (chuỗi IPA của âm tiết, có mang trọng âm chính không)."""
    ph = phonemes(word)
    nuc = [i for i, (p, _) in enumerate(ph) if is_vowel(p)]
    if not nuc:
        return [("".join(p for p, _ in ph), True)]
    cuts = [0]
    for a, b in zip(nuc, nuc[1:]):
        cons = b - a - 1
        cuts.append(a + 1 + (cons // 2 if cons > 1 else 0))     # chia phụ âm ở giữa
    cuts.append(len(ph))
    return [("".join(p for p, _ in ph[cuts[k]:cuts[k + 1]]), any(s == 1 for _, s in ph[cuts[k]:cuts[k + 1]]))
            for k in range(len(nuc))]


# ─── Âm thanh ────────────────────────────────────────────────────────────────

def read_wav(raw: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(raw)) as w:
        sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        data = w.readframes(min(w.getnframes(), sr * MAX_SEC))
    if sw != 2:
        raise ValueError("WAV phải là PCM 16-bit.")
    x = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return resample(x, sr)


def resample(x: np.ndarray, sr: int) -> np.ndarray:
    if sr == SR:
        return x
    n = int(len(x) * SR / sr)
    # lọc thông thấp bằng FFT rồi nội suy — đủ tốt cho giọng nói
    X = np.fft.rfft(x)
    cut = int(len(X) * min(1.0, SR / sr) * 0.95)
    X[cut:] = 0
    y = np.fft.irfft(X, len(x))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), y).astype(np.float32)


def _trim(x: np.ndarray) -> tuple:
    """Bỏ khoảng lặng đầu/cuối (giữ 0.2 s) → (đoạn, giây bắt đầu)."""
    hop = int(0.02 * SR)
    if len(x) < hop * 5:
        return x, 0.0
    e = np.sqrt(np.convolve(x * x, np.ones(hop) / hop, mode="same"))[::hop]
    thr = max(np.percentile(e, 20) * 3, e.max() * 0.05, 1e-3)
    on = np.where(e > thr)[0]
    if not len(on):
        return x, 0.0
    a = max(0, (on[0] - 10) * hop)
    b = min(len(x), (on[-1] + 10) * hop)
    return x[a:b], a / SR


CHUNK, CTX = 4.0, 0.6             # chạy từng đoạn 4 s (+0.6 s ngữ cảnh mỗi bên) → RAM không tăng theo độ dài


def logprobs(x: np.ndarray) -> np.ndarray:
    sess = _load()
    x = ((x - x.mean()) / (x.std() + 1e-7)).astype(np.float32)
    hop = int(FRAME * SR)
    n_frames = len(x) // hop
    step, ctx = int(CHUNK / FRAME), int(CTX / FRAME)
    parts = []
    with _lock:
        if n_frames <= step + 2 * ctx:
            logits = sess.run(None, {"input_values": x[None, :]})[0][0]
        else:
            for f0 in range(0, n_frames, step):
                a = max(0, f0 - ctx)
                b = min(n_frames, f0 + step + ctx)
                out = sess.run(None, {"input_values": x[None, a * hop:b * hop]})[0][0]
                parts.append(out[f0 - a:f0 - a + min(step, n_frames - f0)])
            logits = np.concatenate(parts)
    m = logits.max(axis=1, keepdims=True)
    return logits - m - np.log(np.exp(logits - m).sum(axis=1, keepdims=True))


# ─── CTC ─────────────────────────────────────────────────────────────────────

def _force_align(lp: np.ndarray, ids: list) -> list | None:
    """Viterbi CTC: trả list (khung đầu, khung cuối) cho từng token chuẩn, hoặc None nếu không căn được."""
    T, L = lp.shape[0], len(ids)
    if L == 0 or T < L:
        return None
    S = 2 * L + 1
    ext = [0] * S
    for i, t in enumerate(ids):
        ext[2 * i + 1] = t
    NEG = -1e30
    dp = np.full((T, S), NEG, dtype=np.float64)
    bp = np.zeros((T, S), dtype=np.int8)
    dp[0, 0] = lp[0, 0]
    dp[0, 1] = lp[0, ext[1]]
    ext_a = np.array(ext)
    skip_ok = np.zeros(S, dtype=bool)
    for s in range(2, S):
        skip_ok[s] = ext[s] != 0 and ext[s] != ext[s - 2]
    for t in range(1, T):
        prev = dp[t - 1]
        c0 = prev
        c1 = np.concatenate(([NEG], prev[:-1]))
        c2 = np.where(skip_ok, np.concatenate(([NEG, NEG], prev[:-2])), NEG)
        stack = np.stack([c0, c1, c2])
        arg = stack.argmax(axis=0)
        dp[t] = stack[arg, np.arange(S)] + lp[t, ext_a]
        bp[t] = arg
    s = S - 1 if dp[T - 1, S - 1] >= dp[T - 1, S - 2] else S - 2
    if dp[T - 1, s] <= NEG / 2:
        return None
    path = [0] * T
    for t in range(T - 1, -1, -1):
        path[t] = s
        s -= int(bp[t, s])
    spans = [[None, None] for _ in range(L)]
    for t, s in enumerate(path):
        if s % 2 == 1:
            k = s // 2
            if spans[k][0] is None:
                spans[k][0] = t
            spans[k][1] = t
    # token không có khung nào riêng (hiếm) → mượn khung kề
    for k in range(L):
        if spans[k][0] is None:
            t = spans[k - 1][1] if k and spans[k - 1][1] is not None else 0
            spans[k] = [t, t]
    return [tuple(x) for x in spans]


def _greedy(lp: np.ndarray) -> list:
    """Giải mã tự do: list (token, khung giữa)."""
    best = lp.argmax(axis=1)
    out, prev, start = [], 0, 0
    for t, b in enumerate(list(best) + [0]):
        if b != prev:
            if prev != 0:
                out.append((_inv[int(prev)], (start + t - 1) // 2))
            start = t
        prev = b
    return out


def _edit_align(ref: list, hyp: list) -> list:
    """Căn ref với hyp (Levenshtein, âm tương đương thì không mất điểm). Trả cho mỗi ref: (status, âm hyp)."""
    n, m = len(ref), len(hyp)
    D = np.zeros((n + 1, m + 1))
    D[:, 0] = np.arange(n + 1)
    D[0, :] = np.arange(m + 1) * 0.7
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            sub = 0 if same(ref[i - 1], hyp[j - 1]) else (0.6 if is_vowel(ref[i - 1]) == is_vowel(hyp[j - 1]) else 1.2)
            D[i, j] = min(D[i - 1, j - 1] + sub, D[i - 1, j] + 1, D[i, j - 1] + 0.7)
    out = [None] * n
    i, j = n, m
    while i > 0:
        if j > 0:
            sub = 0 if same(ref[i - 1], hyp[j - 1]) else (0.6 if is_vowel(ref[i - 1]) == is_vowel(hyp[j - 1]) else 1.2)
            if abs(D[i, j] - (D[i - 1, j - 1] + sub)) < 1e-9:
                out[i - 1] = ("ok", hyp[j - 1]) if sub == 0 else ("sub", hyp[j - 1])
                i -= 1; j -= 1; continue
            if abs(D[i, j] - (D[i, j - 1] + 0.7)) < 1e-9:
                j -= 1; continue
        out[i - 1] = ("del", None)
        i -= 1
    return out


# ─── Lỗi hay gặp của người Việt ─────────────────────────────────────────────

TIPS = {
    "θ": "Âm /θ/ (think): đặt đầu lưỡi giữa hai hàm răng, thổi hơi nhẹ — không phải /t/ hay /s/.",
    "ð": "Âm /ð/ (this): đầu lưỡi giữa hai răng như /θ/ nhưng rung dây thanh — không phải /d/ hay /z/.",
    "ʃ": "Âm /ʃ/ (she): tròn môi, lưỡi lùi ra sau hơn /s/, hơi thoát ra rộng như \"suỵt\".",
    "ʒ": "Âm /ʒ/ (vision): như /ʃ/ nhưng rung dây thanh.",
    "tʃ": "Âm /tʃ/ (watch): bật mạnh như \"ch\" nhưng tròn môi hơn, có tiếng nổ nhẹ ở đầu.",
    "dʒ": "Âm /dʒ/ (job): như /tʃ/ nhưng rung dây thanh — không đọc thành \"gi\"/\"z\".",
    "s": "Âm /s/: lưỡi gần lợi trên, xì hơi rõ — đặc biệt ở CUỐI từ (cats, likes).",
    "z": "Âm /z/: như /s/ nhưng rung dây thanh — đuôi -s sau âm hữu thanh (dogs, changes) đọc /z/.",
    "l": "Âm /l/: đầu lưỡi chạm lợi trên, hơi đi hai bên lưỡi; /l/ cuối từ (feel, school) phải giữ lưỡi chạm.",
    "n": "Âm /n/: đầu lưỡi chạm lợi trên, hơi ra mũi — không lẫn với /l/.",
    "ɹ": "Âm /r/: cong lưỡi lên nhưng không chạm, môi hơi tròn — không rung lưỡi như \"r\" tiếng Việt.",
    "v": "Âm /v/: răng trên chạm môi dưới, rung — không đọc thành /b/ hay \"d\".",
    "w": "Âm /w/: tròn môi rồi mở ra — không phải /v/.",
    "iː": "Âm /iː/ (sheep): kéo dài, căng môi như cười.",
    "ɪ": "Âm /ɪ/ (ship): ngắn, thả lỏng, miệng hơi mở hơn /iː/.",
    "æ": "Âm /æ/ (bat): mở miệng rộng, hạ hàm — giữa \"a\" và \"e\".",
    "ɛ": "Âm /e/ (bet): mở vừa, ngắn — không mở rộng như /æ/.",
    "ʌ": "Âm /ʌ/ (cup): ngắn, miệng mở vừa, lưỡi ở giữa — như \"â\".",
    "ɑː": "Âm /ɑː/ (car): mở rộng, kéo dài, lưỡi hạ thấp.",
    "ʊ": "Âm /ʊ/ (book): ngắn, môi hơi tròn, thả lỏng.",
    "uː": "Âm /uː/ (food): kéo dài, môi tròn chu ra.",
    "ɜː": "Âm /ɜː/ (bird, work): miệng hơi mở, lưỡi ở giữa, giọng Mỹ cong lưỡi nhẹ.",
    "eɪ": "Nguyên âm đôi /eɪ/ (day): trượt từ \"e\" sang \"i\" — đừng đọc thành \"ê\" đơn.",
    "aɪ": "Nguyên âm đôi /aɪ/ (time): trượt từ \"a\" sang \"i\".",
    "oʊ": "Nguyên âm đôi /oʊ/ (go): trượt từ \"ô\" sang \"u\", tròn môi dần.",
    "aʊ": "Nguyên âm đôi /aʊ/ (now): trượt từ \"a\" sang \"u\".",
    "ŋ": "Âm /ŋ/ (sing): cuống lưỡi chạm vòm mềm, hơi ra mũi, KHÔNG bật \"g\" ở cuối.",
    "final": "Âm cuối bị nuốt: tiếng Anh phải phát rõ phụ âm cuối — giữ khẩu hình và bật nhẹ ra (nhất là /t/, /d/, /k/, /s/, /z/).",
    "ed": "Đuôi -ed: /t/ sau âm vô thanh (worked), /d/ sau âm hữu thanh (changed), /ɪd/ sau t, d (wanted).",
    "es": "Đuôi -s: /s/ sau âm vô thanh (cats), /z/ sau âm hữu thanh (dogs), /ɪz/ sau s, z, ʃ, tʃ, dʒ (watches).",
}


def _tip(ref: str, got: str | None, final: bool, word: str) -> tuple:
    """(nhãn lỗi ngắn, mẹo) cho 1 âm sai."""
    w = word.lower()
    if final and got is None:
        if w.endswith("ed") and ref in ("t", "d"):
            return "thiếu đuôi -ed", TIPS["ed"]
        if w.endswith("s") and ref in ("s", "z"):
            return "thiếu đuôi -s", TIPS["es"]
        return f"nuốt âm cuối /{ref}/", TIPS["final"]
    label = f"/{ref}/ → /{got}/" if got else f"thiếu /{ref}/"
    return label, TIPS.get(ref) or TIPS.get(ref.rstrip("ː")) or ""


# ─── Chấm ────────────────────────────────────────────────────────────────────

def _gop_score(g: float) -> float:
    """GOP (≤ 0) → 0..100. 0 = model chắc chắn đúng âm đó; < −6 ≈ âm khác hẳn."""
    return float(max(0.0, min(100.0, 100 * math.exp(g / 3.0))))


def _pitch(seg: np.ndarray) -> float:
    if len(seg) < 400:
        return 0.0
    seg = seg - seg.mean()
    ac = np.correlate(seg, seg, mode="full")[len(seg) - 1:]
    lo, hi = SR // 400, SR // 70                      # 70–400 Hz
    if hi >= len(ac) or ac[0] <= 0:
        return 0.0
    k = lo + int(np.argmax(ac[lo:hi]))
    return SR / k if ac[k] > 0.3 * ac[0] else 0.0


# Độ dài "vốn có" của nguyên âm (giây, ước lượng): nguyên âm dài/đôi tự nhiên dài hơn, không phải do nhấn
_INTRINSIC = {"iː": .13, "uː": .13, "ɑː": .14, "ɔː": .14, "ɜː": .14, "æ": .12, "eɪ": .14, "aɪ": .15, "ɔɪ": .15,
              "aʊ": .15, "oʊ": .14, "əʊ": .14, "ɛɹ": .14, "ɑːɹ": .15, "ɔːɹ": .15, "ɪɹ": .14, "ʊɹ": .14, "ɚ": .09,
              "ə": .06, "ɐ": .07, "ᵻ": .06, "ɪ": .07, "i": .08, "ʊ": .07, "ʌ": .08, "ɛ": .09}
# Trọng số cao độ, năng lượng, thời lượng. Thử trên 104 lần đọc (4 giọng TTS × 26 từ): thời lượng từ CTC không
# tin được (CTC phát mỗi âm thành 1 gai) nên bỏ. Chỉ kết luận khi âm tiết nổi nhất hơn hẳn âm tiết thứ 2
# (STRESS_MARGIN): khi đó đúng ~84% nhưng chỉ ~43% số lần đủ chắc — còn lại báo "máy chưa chắc".
STRESS_W = (1.5, 1.0, 0.0)
STRESS_MARGIN = 1.3


def _contours(x: np.ndarray) -> tuple:
    """Cao độ (semitone, 0 = vô thanh) và năng lượng (dB) theo khung 20 ms."""
    hop, win = int(FRAME * SR), int(0.04 * SR)
    n = len(x) // hop
    pitch, energy = np.zeros(n), np.zeros(n)
    for t in range(n):
        seg = x[t * hop: t * hop + win]
        e = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
        energy[t] = 20 * math.log10(e + 1e-5)
        f0 = _pitch(seg) if len(seg) >= win else 0.0
        pitch[t] = 12 * math.log2(f0 / 100) if f0 else 0.0
    return pitch, energy


def _stress_feats(pitch, energy, spans, vowels) -> np.ndarray:
    """Mỗi nguyên âm: lấy gai CTC làm tâm, nhân âm tiết = dải khung liền kề có năng lượng ≥ đỉnh − 6 dB
    (không vượt quá tâm nguyên âm bên cạnh). Đặc trưng: đỉnh cao độ, đỉnh năng lượng, độ rộng nhân / độ dài vốn có."""
    centers = [(a + b) // 2 for a, b in spans]
    n, T = len(spans), len(energy)
    out = []
    for i, (c, v) in enumerate(zip(centers, vowels)):
        lo = (centers[i - 1] + c) // 2 + 1 if i else max(0, c - 15)
        hi = (c + centers[i + 1]) // 2 - 1 if i + 1 < n else min(T - 1, c + 15)
        lo, hi = max(0, lo), max(min(T - 1, hi), lo)
        win = slice(max(lo, c - 3), min(hi, c + 3) + 1)
        peak = float(energy[win].max()) if T else 0.0
        a = b = min(max(c, lo), hi)
        while a > lo and energy[a - 1] >= peak - 6:
            a -= 1
        while b < hi and energy[b + 1] >= peak - 6:
            b += 1
        pv = pitch[a:b + 1]
        pv = pv[pv != 0]
        dur = (b - a + 1) * FRAME / _INTRINSIC.get(v, .09)
        if i == n - 1:
            dur /= 1.35
        out.append((float(pv.max()) if len(pv) else np.nan, peak, dur))
    f = np.array(out, dtype=float)
    if np.isnan(f[:, 0]).all():
        f[:, 0] = 0
    else:
        f[np.isnan(f[:, 0]), 0] = np.nanmin(f[:, 0])
    return f


def _prominence(f: np.ndarray, w=None) -> np.ndarray:
    w = w or STRESS_W
    z = np.zeros(len(f))
    for c in range(3):
        col = f[:, c]
        if col.std() > 1e-6:
            z += w[c] * (col - col.mean()) / col.std()
    return z


def score(pcm: np.ndarray, text: str, focus: list | None = None, focus_final: bool = False) -> dict:
    """Chấm 1 lần nói `text`. focus: các âm cần soi kỹ (bài cặp âm), vd ['θ'];
    focus_final: soi kỹ phụ âm cuối từ (bài âm cuối / -s / -ed).
    Trả {"score", "words": [{w, ipa, score, phones: [{p, s, st, got, gop}], issues}], "stress": [...], "issues": [...]}"""
    if not available():
        raise RuntimeError("Chưa cài model chấm phát âm trên server.")
    ws = words_of(text)
    if not ws:
        raise ValueError("Câu mẫu không có từ tiếng Anh.")
    ref, owner = [], []                    # token chuẩn và (chỉ số từ, chỉ số âm trong từ)
    in_sentence = len(ws) > 1
    for wi, w in enumerate(ws):
        for pi, (p, s) in enumerate(phonemes(w, in_sentence)):
            ref.append((p, s)); owner.append((wi, pi))
    x, t0 = _trim(pcm)
    if len(x) < SR * 0.25 or float(np.abs(x).max()) < 0.01:
        raise ValueError("Không nghe thấy gì — hãy nói gần micro hơn.")
    lp = logprobs(x)
    ids = [_vocab[p] for p, _ in ref]
    spans = _force_align(lp, ids)
    hyp = _greedy(lp)
    st = _edit_align([p for p, _ in ref], [h for h, _ in hyp])
    best_nb = lp[:, 1:].max(axis=1)        # âm (không phải blank) khả dĩ nhất mỗi khung
    word_end = [k == len(ref) - 1 or owner[k + 1][0] != owner[k][0] for k in range(len(ref))]
    phones = []
    for k, (p, s) in enumerate(ref):
        g = -10.0
        if spans:
            a, b = spans[k]
            g = float(np.mean(lp[a:b + 1, ids[k]] - best_nb[a:b + 1]))
        status, got = st[k]
        strict = (bool(focus) and p in focus) or (focus_final and word_end[k] and not is_vowel(p))
        # Kết hợp 2 tín hiệu: giải mã tự do (máy nghe ra âm gì) + GOP (âm chuẩn có khả dĩ không ở đoạn đó).
        # Giải mã tự do báo sai nhưng GOP gần 0 → máy phân vân, không bắt lỗi.
        if status == "ok":
            lvl = "ok" if g > -3.5 else "minor"
        elif strict:                                          # âm đang luyện: nuốt là sai, thay chỉ tha khi GOP ≈ 0
            lvl = "bad" if status == "del" or g < -1.2 else "minor"
        elif status == "del":
            lvl = "bad" if g < -1.0 else "minor"
        elif status == "sub" and word_end[k] and any({p, got} <= grp for grp in _FINAL_VOICING):
            lvl = "minor"
        elif status == "sub" and is_vowel(p) and got and is_vowel(got) and not strict:
            lvl = "ok" if g > -1.0 else "minor"               # lệch nguyên âm nhẹ: không tính lỗi (trừ âm đang luyện)
        elif g > -0.7:
            lvl = "ok"
        elif g > -2.5:
            lvl = "minor"
        else:
            lvl = "bad"
        if lvl == "bad" and not strict and in_sentence and ws[owner[k][0]].lower() in FUNCTION:
            lvl = "minor"                                     # hư từ nói lướt là bình thường
        sc = {"ok": max(80.0, _gop_score(g)), "minor": 60.0, "bad": min(35.0, _gop_score(g))}[lvl]
        phones.append({"p": p, "s": s, "st": status, "got": got if status == "sub" else None, "lvl": lvl,
                       "gop": round(g, 2), "score": round(sc), "span": spans[k] if spans else None})
    words, all_issues = [], []
    for wi, w in enumerate(ws):
        ph = [phones[k] for k in range(len(ref)) if owner[k][0] == wi]
        last_cons = max((i for i, q in enumerate(ph) if not is_vowel(q["p"])), default=-1)
        issues = []
        for i, q in enumerate(ph):
            if q["lvl"] == "ok":
                continue
            final = i == len(ph) - 1 and i == last_cons
            lab, tip = _tip(q["p"], q["got"], final, w)
            issues.append({"phone": q["p"], "got": q["got"], "label": lab, "tip": tip, "final": final,
                           "level": q["lvl"]})
        wsc = float(np.mean([q["score"] for q in ph])) if ph else 0.0
        nbad = sum(q["lvl"] == "bad" for q in ph)
        if nbad:
            wsc = min(wsc, 60 - 10 * (nbad - 1))
        elif any(q["lvl"] == "minor" for q in ph):
            wsc = min(wsc, 85)
        wsc = round(max(0.0, wsc))
        for q in ph:
            q.pop("span", None)
        words.append({"w": w, "ipa": ipa(w, in_sentence), "score": wsc, "phones": ph, "issues": issues})
        all_issues += [dict(i, word=w) for i in issues]
    # trọng âm: chỉ cho từ ≥ 2 âm tiết
    stress = []
    if spans:
        pitch, energy = _contours(x)
        for wi, w in enumerate(ws):
            ks = [k for k in range(len(ref)) if owner[k][0] == wi and is_vowel(ref[k][0])]
            if len(ks) < 2:
                continue
            z = _prominence(_stress_feats(pitch, energy, [spans[k] for k in ks], [ref[k][0] for k in ks]))
            exp = next((i for i, k in enumerate(ks) if ref[k][1] == 1), None)
            o = np.sort(z)[::-1]
            stress.append({"word": w, "expected": exp, "got": int(np.argmax(z)),
                           "confident": bool(o[0] - o[1] >= STRESS_MARGIN),
                           "prominence": [round(float(v), 2) for v in z]})
    if focus:
        for wd in words:
            for q in wd["phones"]:
                q["focus"] = q["p"] in focus
    overall = round(float(np.mean([wd["score"] for wd in words])))
    return {"score": overall, "words": words, "stress": stress, "issues": all_issues,
            "heard": "".join(h for h, _ in hyp), "seconds": round(len(x) / SR, 2), "start": round(t0, 2), "engine": "phoneme"}
