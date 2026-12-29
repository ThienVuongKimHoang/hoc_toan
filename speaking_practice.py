"""Luyện Speaking IELTS: thi thử đủ Part 1-2-3 hoặc luyện lẻ từng part.

Code quyết định chủ đề, số câu, giới hạn thời gian; AI viết câu hỏi và chấm phần ngôn ngữ.
Giọng nói → chữ bằng Groq Whisper (timestamp từng từ). Fluency (phần trôi chảy) và Pronunciation
do CODE tính từ tốc độ nói, khoảng lặng, từ ngập ngừng, độ tin cậy của Whisper — chỉ là ƯỚC LƯỢNG,
không đo được ngữ điệu, trọng âm. LLM chấm Lexical, Grammar và phần mạch lạc của Fluency & Coherence
dựa trên transcript. Band tổng do code gộp, làm tròn theo quy tắc IELTS.
"""
from __future__ import annotations

import asyncio
import os
import random
import re
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

import listening_practice as lp

AUDIO_DIR = lp.AUDIO_DIR / "speaking"
WHISPER_MODEL = "whisper-large-v3"
MAX_UPLOAD = 10 * 1024 * 1024
EXAMINERS = ["en-GB-RyanNeural", "en-GB-SoniaNeural", "en-GB-ThomasNeural", "en-GB-LibbyNeural"]
MODEL_VOICES = {"en-GB-RyanNeural": "en-GB-SoniaNeural", "en-GB-SoniaNeural": "en-GB-RyanNeural",
                "en-GB-ThomasNeural": "en-GB-LibbyNeural", "en-GB-LibbyNeural": "en-GB-ThomasNeural"}
_GENDER = {v: g for g, vs in lp.VOICES.items() for v in vs}

# giới hạn ghi âm (giây) và độ dài "đủ" của câu trả lời theo từng loại câu
LIMITS = {"p1": 60, "p2": 125, "p2f": 45, "p3": 90}
GOOD_LEN = {"p1": (15, 45), "p2": (90, 125), "p2f": (8, 30), "p3": (30, 75),
            # luyện phản xạ (speaking_reflex.py)
            "quick": (8, 20), "minute": (50, 60), "translate": (1, 12), "pace": (10, 600)}
PART_OF = {"p1": 1, "p2": 2, "p2f": 2, "p3": 3}

PART1_TOPICS = [
    "your hometown", "your home or accommodation", "your work or studies", "your neighbourhood", "weekends",
    "music", "reading", "sport and exercise", "food and cooking", "shopping", "the weather", "public transport",
    "mobile phones", "social media", "photography", "art", "holidays", "friends", "birthdays", "television",
    "films", "the internet", "plants and gardening", "animals and pets", "handwriting", "keeping fit",
    "morning routines", "going out at night", "museums", "colours", "time management", "noise", "gifts",
    "walking", "sleep", "online learning", "drinking tea or coffee", "hats and clothes", "the sea", "names",
]

# Đề thật luôn mở Part 1 bằng 1 trong 3 chủ đề "bạn là ai" (làm gì / quê / nơi ở), sau đó 2 chủ đề khác
INTRO_TOPICS = ["your work or studies", "your hometown", "your home or accommodation"]
OTHER_P1_TOPICS = [t for t in PART1_TOPICS if t not in INTRO_TOPICS]

CUE_THEMES = [
    "a person who has inspired you", "a teacher who influenced you", "a friend you enjoy spending time with",
    "an elderly person you respect", "a famous person you would like to meet", "a skill you learned as an adult",
    "a book that made you think", "a film you enjoyed watching", "a piece of technology you use every day",
    "a gift you gave to someone", "a time you helped a stranger", "a time you had to wait for something",
    "a time you changed your mind", "a decision that was difficult to make", "a goal you hope to achieve",
    "a time you were very busy", "a journey you remember well", "a place you would like to visit in the future",
    "a park or garden you like", "a building you find interesting", "a crowded place you have been to",
    "a quiet place where you like to relax", "a city you have visited", "a traditional festival in your country",
    "a celebration you attended", "a meal you remember well", "an outdoor activity you enjoy",
    "a sport you would like to try", "a piece of advice you received", "a time you learned something from a mistake",
    "a website or app you find useful", "an interesting conversation you had", "a time you were late",
    "a habit you want to change", "a news story that interested you", "a song or piece of music that is special to you",
    "a time you received good service", "an environmental problem in your area", "a team project you worked on",
    "something you bought that you were not happy with", "a time you tried a new food", "a time you felt proud of a family member",
]

FILLERS = {"um", "uh", "er", "erm", "uhm", "umm", "hmm", "ah", "eh", "mm", "hm", "uh-huh"}


# ─── Sinh đề ────────────────────────────────────────────────────────────────

def _q(s) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if 3 <= len(s.split()) <= 30 else ""


def _gen(llm, p1_topics: list, theme: str | None, n_p1: int, n_p3: int, topic_hint: str) -> dict:
    want = []
    if p1_topics:
        want.append(f'"part1": for EACH of these Part 1 topics {p1_topics}, {n_p1} short personal questions '
                    f'(familiar, everyday, the way a real examiner asks; start with simple ones).')
    if theme:
        want.append(f'"part2": a Part 2 cue card for the theme "{theme}". "title" starts with "Describe", '
                    f'"points": exactly 4 prompts — the first 3 start with a question word (who/what/when/where/how), '
                    f'the 4th starts with "and explain ..." . "followup": ONE short rounding-off question (yes/no or brief).')
        if n_p3:
            want.append(f'"part3": {n_p3} Part 3 discussion questions linked to the Part 2 theme but ABSTRACT and '
                        f'general (society, comparison past/present, advantages/disadvantages, future, opinion with reasons). '
                        f'Never personal. Progressively more demanding.')
    hint = f"\nIf natural, connect the topics to: {topic_hint}." if topic_hint else ""
    return llm.json([
        {"role": "system", "content": "You are an experienced IELTS Speaking examiner writing authentic test questions. Return ONLY valid JSON."},
        {"role": "user", "content": "Write IELTS Speaking questions.\n" + "\n".join(want) + hint + """
Questions must be natural spoken English, one question each (no double questions joined by "and"), no numbering.
Return JSON:
{"part1": [{"topic": "...", "questions": ["...?"]}],
 "part2": {"title": "Describe ...", "points": ["who ...", "...", "...", "and explain ..."], "followup": "...?"},
 "part3": ["...?"]}
Leave out keys that were not requested."""},
    ], temperature=0.85, max_tokens=1800)


def _parse(data: dict, p1_topics: list, theme: str | None, n_p1: int, n_p3: int) -> dict:
    out = {"p1": [], "cue": None, "followup": "", "p3": []}
    got = {str(x.get("topic", "")).lower(): x for x in (data.get("part1") or []) if isinstance(x, dict)}
    for i, t in enumerate(p1_topics):
        x = got.get(t.lower()) or ((data.get("part1") or [None] * 9)[i] if i < len(data.get("part1") or []) else None)
        qs = [q for q in (_q(s) for s in ((x or {}).get("questions") or [])) if q.endswith("?")][:n_p1]
        if len(qs) >= 2:
            out["p1"].append({"topic": t, "questions": qs})
    if theme:
        c = data.get("part2") if isinstance(data.get("part2"), dict) else {}
        title = re.sub(r"\s+", " ", str(c.get("title") or "")).strip().rstrip(".")
        pts = [re.sub(r"\s+", " ", str(p)).strip().rstrip(".?") for p in (c.get("points") or []) if str(p).strip()][:4]
        if title.lower().startswith("describe") and len(pts) >= 3:
            pts[-1] = "and explain " + re.sub(r"^(and\s+)?(explain\s+)?", "", pts[-1], flags=re.I)
            out["cue"] = {"title": title, "points": pts, "theme": theme}
            out["followup"] = _q(c.get("followup")) if str(c.get("followup") or "").strip().endswith("?") else ""
        out["p3"] = [q for q in (_q(s) for s in (data.get("part3") or [])) if q.endswith("?")][:n_p3]
    return out


def _leads(kind: str, first_in_part: bool, topic: str = "", theme: str = "") -> str:
    if kind == "p1" and first_in_part:
        return f"In this first part, I'd like to ask you some questions about yourself. Let's talk about {topic}."
    if kind == "p1" and topic:
        return f"Now let's talk about {topic}."
    if kind == "p2":
        return ("Now I'm going to give you a topic, and I'd like you to talk about it for one to two minutes. "
                "Before you talk, you'll have one minute to think about what you're going to say. "
                "You can make some notes if you wish. Here is your topic.")
    if kind == "p3" and first_in_part:
        return (f"We've been talking about {theme or 'this topic'}, and I'd like to discuss with you "
                f"one or two more general questions related to this.")
    return ""


def generate(llm, mode: str = "test", part: int = 0, topic_hint: str = "", recent: list | None = None) -> dict:
    """mode test: Part 1 (chủ đề mở đầu + 2 chủ đề, × 3 câu) + Part 2 + 5 câu Part 3. drill: 1 part (P1 6 câu / cue card / P3 5 câu)."""
    mode = "drill" if mode == "drill" else "test"
    part = part if part in (1, 2, 3) else 1
    topic_hint = (topic_hint or "").strip()[:120]
    recent = set(recent or [])
    themes = [t for t in CUE_THEMES if t not in recent] or CUE_THEMES
    p1_topics, theme, n_p1, n_p3 = [], None, 4, 0
    if mode == "test":         # Part 1: chủ đề mở đầu + 2 chủ đề quen thuộc, mỗi chủ đề 3 câu (~4–5 phút như thi thật)
        theme, n_p1, n_p3 = random.choice(themes), 3, 5
        # chủ đề Part 1 không được trùng chủ đề cue card (vd. "gifts" với "Describe a gift…")
        stems = {w[:4] for w in re.findall(r"[a-z]{4,}", theme.lower())} - {"your", "some", "time", "that", "with", "when", "abou", "desc"}
        pool = [t for t in OTHER_P1_TOPICS if not {w[:4] for w in re.findall(r"[a-z]{4,}", t)} & stems]
        p1_topics = [random.choice(INTRO_TOPICS)] + random.sample(pool or OTHER_P1_TOPICS, 2)
    elif part == 1:
        p1_topics, n_p1 = random.sample(PART1_TOPICS, 2), 3
    else:
        theme, n_p3 = random.choice(themes), (5 if part == 3 else 0)

    parsed = None
    for _ in range(2):          # thiếu phần nào thì sinh lại cả lượt 1 lần
        parsed = _parse(_gen(llm, p1_topics, theme, n_p1, n_p3, topic_hint), p1_topics, theme, n_p1, n_p3)
        ok = (not p1_topics or len(parsed["p1"]) == len(p1_topics)) and (not theme or parsed["cue"]) \
            and (n_p3 == 0 or len(parsed["p3"]) >= 4)
        if ok:
            break
    else:
        if not (parsed["p1"] or parsed["cue"]):
            raise ValueError("AI sinh đề thiếu câu, vui lòng tạo lại.")

    qs = []
    for ti, grp in enumerate(parsed["p1"]):
        for qi, text in enumerate(grp["questions"]):
            qs.append({"kind": "p1", "text": text, "topic": grp["topic"],
                       "lead": _leads("p1", ti == 0 and qi == 0, grp["topic"]) if qi == 0 else ""})
    if parsed["cue"]:
        c = parsed["cue"]
        qs.append({"kind": "p2", "text": c["title"] + ".", "cue": c, "lead": _leads("p2", True)})
        if mode == "test" and parsed["followup"]:
            qs.append({"kind": "p2f", "text": parsed["followup"], "lead": ""})
        for i, text in enumerate(parsed["p3"]):
            qs.append({"kind": "p3", "text": text, "lead": _leads("p3", i == 0, theme=c["theme"])})
    if part == 3 and mode == "drill" and qs and qs[0]["kind"] == "p2":
        qs = [q for q in qs if q["kind"] == "p3"]       # luyện Part 3: chỉ giữ câu Part 3 (cue card để làm ngữ cảnh)
        if qs:
            qs[0]["lead"] = f"I'd like to discuss with you some general questions related to {theme}."
    if not qs:
        raise ValueError("AI sinh đề thiếu câu, vui lòng tạo lại.")
    for i, q in enumerate(qs, 1):
        q["id"] = i
        q["part"] = PART_OF[q["kind"]]
        q["limit"] = LIMITS[q["kind"]]
    data = {"mode": mode, "part": 0 if mode == "test" else part, "theme": theme or "", "topic": topic_hint,
            "p1Topics": p1_topics, "examiner": random.choice(EXAMINERS), "dir": uuid.uuid4().hex,
            "questions": qs, "model": llm.last_model}
    asyncio.run(_render_questions(data))
    return data


def set_dir(data: dict) -> Path:
    return AUDIO_DIR / re.sub(r"[^0-9a-f]", "", str(data.get("dir") or "")) if data.get("dir") else AUDIO_DIR / "_none"


async def _tts(text: str, voice: str, sem) -> "lp.array.array":
    pcm = lp._silence(0.2)
    pcm.extend(await lp._speak(lp._say(text), voice, _GENDER.get(voice, "female"), "-3%", sem))
    pcm.extend(lp._silence(0.25))
    return pcm


async def _render_questions(data: dict) -> None:
    sem = asyncio.Semaphore(5)
    d = set_dir(data)
    d.mkdir(parents=True, exist_ok=True)

    async def one(q):
        text = " ".join(x for x in (q.get("lead"), q["text"]) if x)
        pcm = await _tts(text, data["examiner"], sem)
        (d / f"q{q['id']}.mp3").write_bytes(lp._encode_mp3(pcm))
        q["duration"] = round(len(pcm) / lp.SAMPLE_RATE, 1)

    await asyncio.gather(*(one(q) for q in data["questions"]))


def question_audio(data: dict, qid: int) -> Path:
    return set_dir(data) / f"q{int(qid)}.mp3"


def answer_audio(data: dict, name: str) -> Path:
    return set_dir(data) / re.sub(r"[^0-9a-zA-Z_.-]", "", name or "_")


def model_audio(data: dict, aid: int) -> Path:
    return set_dir(data) / f"m{int(aid)}.mp3"


def render_model(data: dict, aid: int, text: str) -> Path:
    path = model_audio(data, aid)
    if not path.is_file():
        voice = MODEL_VOICES.get(data.get("examiner"), "en-GB-SoniaNeural")
        pcm = asyncio.run(_tts(text, voice, asyncio.Semaphore(1)))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(lp._encode_mp3(pcm))
    return path


def remove_files(data: dict) -> None:
    d = set_dir(data)
    if d.is_dir() and d.parent == AUDIO_DIR:
        shutil.rmtree(d, ignore_errors=True)


def public_view(data: dict) -> dict:
    return {k: v for k, v in data.items() if k != "dir"}


# ─── Giọng nói → chữ ───────────────────────────────────────────────────────

def transcribe(audio: bytes, filename: str = "answer.webm") -> dict:
    keys = [v for k, v in sorted(os.environ.items()) if k.startswith("GROQ_API_KEY") and v]
    last = None
    for key in keys:
        try:
            r = httpx.post("https://api.groq.com/openai/v1/audio/transcriptions",
                           headers={"Authorization": f"Bearer {key}"}, timeout=90,
                           files={"file": (filename, audio, "application/octet-stream")},
                           # prompt có "um, uh" để Whisper giữ lại từ ngập ngừng thay vì tự làm sạch
                           data={"model": WHISPER_MODEL, "response_format": "verbose_json", "language": "en",
                                 "temperature": "0", "timestamp_granularities[]": ["word", "segment"],
                                 "prompt": "Umm, let me think, uh... Well, I mean, like, er, I'd say, hmm, it's quite, um, interesting."})
            if r.status_code in (401, 403, 429) or r.status_code >= 500:
                last = RuntimeError(f"Groq {r.status_code}: {r.text[:200]}")
                continue
            r.raise_for_status()
            return r.json()
        except httpx.HTTPError as e:
            last = e
    raise RuntimeError(f"Không chuyển được giọng nói thành chữ: {last}")


# ─── Chỉ số do code tính ─────────────────────────────────────────────────────

def _norm(w: str) -> str:
    return re.sub(r"[^a-z0-9'-]", "", w.lower().replace("’", "'"))


def half(x: float) -> float:
    return round(x * 2) / 2


def ielts_round(x: float) -> float:
    """IELTS: .25 lên .5, .75 lên số nguyên kế tiếp."""
    import math
    return math.floor(x * 2 + 0.5) / 2


def speech_metrics(stt: dict, kind: str, silences: list | None = None) -> dict:
    words = [w for w in (stt.get("words") or []) if _norm(w.get("word", ""))]
    segs = stt.get("segments") or []
    dur = float(stt.get("duration") or (words[-1]["end"] if words else 0))
    if not words:
        return {"words": 0, "duration": round(dur, 1), "tokens": [], "empty": True}
    start, end = words[0]["start"], words[-1]["end"]
    span = max(1.0, end - start)

    # khoảng lặng: ưu tiên bản trình duyệt đo theo âm lượng; không có thì đoán từ khe giữa các từ
    # (Whisper hay kéo dài từ đứng trước khoảng lặng → trừ phần dài hơn mức bình thường của từ)
    pause_before = [0.0] * len(words)
    if silences:
        for s0, s1 in silences:
            if s1 - s0 < 0.5 or s1 <= start + 0.1 or s0 >= end - 0.1:
                continue
            i = next((k for k, w in enumerate(words) if w["start"] >= s1 - 0.35), None)
            if i:
                pause_before[i] = max(pause_before[i], round(s1 - s0, 1))
    else:
        for i in range(1, len(words)):
            prev = words[i - 1]
            expect = 0.12 + 0.07 * len(_norm(prev["word"]))
            stretch = max(0.0, (prev["end"] - prev["start"]) - expect - 0.15)
            gap = max(0.0, words[i]["start"] - prev["end"])
            pause_before[i] = round(gap + stretch, 1)

    unclear_seg = [(s["start"], s["end"]) for s in segs
                   if float(s.get("avg_logprob", 0)) < -0.75 or float(s.get("no_speech_prob", 0)) > 0.5]
    tokens, fillers, reps, prev_w = [], 0, 0, ""
    for i, w in enumerate(words):
        n = _norm(w["word"])
        f = n.strip("-") in FILLERS
        fillers += f
        rep = (not f) and n == prev_w and n not in ("very", "so", "that", "had")
        reps += rep
        if not f:
            prev_w = n
        mid = (w["start"] + w["end"]) / 2
        # nghỉ sau dấu chấm/phẩy là tự nhiên → chỉ tính khi ≥ 1.2 s
        after_punct = i > 0 and words[i - 1]["word"].strip()[-1:] in ".,?!;:"
        thr = 1.2 if after_punct else 0.7
        tokens.append({"w": w["word"].strip(), "p": pause_before[i] if pause_before[i] >= thr else 0,
                       "f": int(f), "r": int(rep), "u": int(any(a <= mid <= b for a, b in unclear_seg))})

    content = [t for t in tokens if not t["f"]]
    n_words = len(content)
    wpm = round(n_words / span * 60)
    minutes = max(span, 30) / 60          # câu ngắn: 1 chỗ ngắt không bị phóng thành "nhiều lần/phút"
    p_mid = sum(1 for t in tokens if 0.7 <= t["p"] < 2)
    p_long = sum(1 for t in tokens if t["p"] >= 2)
    total = sum(float(s["end"]) - float(s["start"]) for s in segs) or span
    avg_lp = sum(float(s.get("avg_logprob", 0)) * (float(s["end"]) - float(s["start"])) for s in segs) / total if segs else -0.3
    unclear = sum(t["u"] for t in tokens) / len(tokens)
    return {"words": n_words, "duration": round(dur, 1), "speech": round(span, 1), "wpm": wpm,
            "pausesMid": p_mid, "pausesLong": p_long,
            "pausesPerMin": round((p_mid + 2 * p_long) / minutes, 1),
            "fillers": fillers, "fillersPer100": round(fillers / max(1, n_words) * 100, 1),
            "repeats": reps, "avgLogprob": round(avg_lp, 3), "unclearPct": round(unclear * 100),
            "goodLen": GOOD_LEN[kind], "tokens": tokens, "pauseSource": "audio" if silences else "words"}


def fluency_band(m: dict, kind: str) -> tuple[float, list]:
    """Phần TRÔI CHẢY của Fluency & Coherence (tốc độ, ngắt quãng, ngập ngừng, độ dài). Trả (band, lý do)."""
    b, why = 9.0, []
    wpm = m["wpm"]
    if wpm < 75:
        b -= 3; why.append(f"nói rất chậm ({wpm} từ/phút)")
    elif wpm < 95:
        b -= 2; why.append(f"nói chậm ({wpm} từ/phút)")
    elif wpm < 115:
        b -= 1; why.append(f"tốc độ hơi chậm ({wpm} từ/phút)")
    elif wpm > 210:
        b -= 0.5; why.append(f"nói quá nhanh ({wpm} từ/phút)")
    ppm = m["pausesPerMin"]
    if ppm > 4:
        cut = min(2.5, (ppm - 4) * 0.3)
        b -= cut; why.append(f"ngắt quãng nhiều ({m['pausesMid']} chỗ ngắt, {m['pausesLong']} chỗ ngắt dài)")
    if m["fillersPer100"] > 3:
        cut = min(1.5, (m["fillersPer100"] - 3) * 0.2)
        b -= cut; why.append(f"nhiều từ ngập ngừng ({m['fillers']} lần um/uh)")
    if m["repeats"] / max(1, m["words"]) * 100 > 2:
        b -= min(1.0, m["repeats"] * 0.25); why.append(f"lặp từ / tự sửa {m['repeats']} lần")
    lo, _ = GOOD_LEN[kind]
    if m["speech"] < lo:
        cut = min(2.5, (lo - m["speech"]) / lo * 3)
        b -= cut; why.append(f"trả lời ngắn ({m['speech']:.0f} giây, nên ≥ {lo} giây)")
    return max(3.0, min(9.0, half(b))), why


def pron_band(m: dict) -> float:
    """ƯỚC LƯỢNG Pronunciation từ độ chắc chắn của Whisper (máy nghe rõ ≈ người nghe dễ hiểu). Tối đa 8."""
    lp_ = m["avgLogprob"]
    steps = [(-0.15, 8), (-0.25, 7.5), (-0.35, 7), (-0.48, 6.5), (-0.62, 6), (-0.8, 5.5), (-1.0, 5)]
    b = next((v for t, v in steps if lp_ >= t), 4.5)
    b -= min(1.5, m["unclearPct"] / 100 * 5)
    return max(4.0, min(8.0, half(b)))


# ─── Chấm ────────────────────────────────────────────────────────────────────

_RUBRIC = """IELTS Speaking band descriptors (public version, condensed):
Coherence (part of Fluency & Coherence): 9 fully coherent, topic fully developed; 8 develops topics coherently and appropriately;
7 speaks at length, uses a range of connectives and discourse markers with some flexibility; 6 willing to speak at length,
uses connectives but not always appropriately; 5 over-uses certain connectives, simple speech; 4 links basic sentences with
repetitious simple connectives; 3 limited ability to link.
Lexical Resource: 9 full flexibility and precision; 8 wide resource used readily and flexibly, skilful use of less common
and idiomatic items with occasional inaccuracies; 7 flexible use, some less common/idiomatic vocabulary, awareness of style
and collocation with some inappropriate choices; 6 wide enough to discuss topics at length, meaning clear despite
inappropriacies, generally paraphrases successfully; 5 manages familiar topics with limited flexibility, attempts paraphrase
with mixed success; 4 sufficient for familiar topics only, frequent errors in word choice.
Grammatical Range & Accuracy: 9 full range, consistently accurate; 8 wide range flexibly used, majority error-free, occasional
inappropriacies; 7 range of complex structures with some flexibility, frequently error-free sentences though some errors
persist; 6 mix of simple and complex structures with limited flexibility, frequent errors in complex structures that rarely
impede communication; 5 basic sentence forms with reasonable accuracy, limited complex structures with errors;
4 basic forms, some correct simple sentences, subordinate structures rare, errors frequent."""


def _in(quote: str, text: str) -> bool:
    q = re.sub(r"[^a-z0-9' ]", "", quote.lower())
    t = re.sub(r"[^a-z0-9' ]", "", text.lower())
    q, t = re.sub(r"\s+", " ", q).strip(), re.sub(r"\s+", " ", t)
    return len(q) >= 3 and q in t


def _kept(quote: str, fix: str) -> float:
    q = [w for w in (_norm(x) for x in quote.split()) if w and w not in FILLERS]
    f = {_norm(x) for x in fix.split()}
    return sum(w in f for w in q) / len(q) if q else 0.0


def _transcript_marked(m: dict) -> str:
    out = []
    for t in m["tokens"]:
        if t["p"] >= 0.7:
            out.append(f"[pause {t['p']}s]")
        out.append(t["w"])
    return " ".join(out)


def grade_answer(llm, q: dict, transcript: str, m: dict, cue: dict | None = None) -> dict:
    kind = q["kind"]
    part = PART_OF[kind]
    task = {"p1": "Part 1 (short personal answer, 2-4 sentences expected)",
            "p2": "Part 2 long turn (1-2 minutes on the cue card)",
            "p2f": "Part 2 rounding-off question (one or two sentences expected)",
            "p3": "Part 3 discussion (developed, abstract answer with reasons and examples expected)"}[kind]
    cue_txt = ""
    if cue:
        cue_txt = f"\nCUE CARD: {cue['title']}\nYou should say: " + "; ".join(cue["points"])
    res = llm.json([
        {"role": "system", "content": "You are a strict, experienced IELTS Speaking examiner and teacher of Vietnamese learners. "
                                      "Return ONLY valid JSON. Explanations in Vietnamese, corrections in English."},
        {"role": "user", "content": f"""{_RUBRIC}

Assess ONE answer from {task}.
QUESTION: {q['text']}{cue_txt}
TRANSCRIPT (automatic speech-to-text; [pause Xs] marks silences; fillers kept): {_transcript_marked(m)}
The answer lasted {m['speech']:.0f} s, {m['words']} words.

Rules:
- Judge ONLY coherence/development, lexical resource and grammar from the transcript. Do NOT judge pronunciation or speed
  (the code measures those). Do not penalise missing punctuation or capitalisation — it is a transcript of speech.
- Be realistic and consistent: plain, simple speech with frequent errors is 5-5.5; clear but mostly simple speech with some
  errors is 6; accurate speech that USES less common vocabulary, idiomatic collocations or complex structures (inversion,
  conditionals, relative clauses) correctly is 7-8, even in a fairly short answer. Do not inflate, do not deflate.
  An answer with fewer than {20 if part != 2 else 70} words cannot show range: lexical/grammar at most 6.
- "relevance": "ok" / "partial" / "off" — does it answer the question?
- "errors": real language mistakes only (grammar, word choice, collocation), each "quote" copied EXACTLY from the transcript
  (3-12 words), "fix" the SAME words corrected (minimal edit), "why" one short Vietnamese explanation. Max 6.
  Do not list fillers, off-topic content or missing ideas as errors — relevance is judged separately.
- "improved": the student's OWN answer rewritten at band 7.5 — keep their ideas and order, fix errors, upgrade wording, natural spoken style.
- "model": a fresh band-8.5 sample answer to the same question, natural SPOKEN English (contractions, discourse markers like
  "Well," "To be honest," but no rare-word stacking), length suited to the part ({'40-70' if kind in ('p1', 'p2f') else ('180-230' if kind == 'p2' else '90-130')} words{', covering every cue point' if kind == 'p2' else ''}).
- "good": 1-3 things done well (Vietnamese, specific). "tips": 2-3 concrete Vietnamese tips for next time.
- Do not state any band number in the text fields.

Return JSON:
{{"coherence": 6.0, "lexical": 6.0, "grammar": 6.0, "relevance": "ok",
  "errors": [{{"quote": "...", "fix": "...", "why": "..."}}],
  "good": ["..."], "tips": ["..."], "improved": "...", "model": "..."}}"""},
    ], temperature=0.2, max_tokens=2600)

    def band(v, lo=2.0):
        try:
            return max(lo, min(9.0, half(float(v))))
        except (TypeError, ValueError):
            return 5.0

    coh, lex, gra = band(res.get("coherence")), band(res.get("lexical")), band(res.get("grammar"))
    rel = res.get("relevance") if res.get("relevance") in ("ok", "partial", "off") else "ok"
    if rel == "off":
        coh = min(coh, 4.0)
    elif rel == "partial":
        coh = min(coh, 5.5)
    short = m["words"] < (20 if part != 2 else 70)
    if short:
        lex, gra = min(lex, 6.0), min(gra, 6.0)
    errors = []
    for e in res.get("errors") or []:
        if isinstance(e, dict) and _in(str(e.get("quote", "")), transcript) and str(e.get("fix", "")).strip() \
                and str(e.get("fix")).strip().lower() != str(e.get("quote")).strip().lower() \
                and _kept(str(e["quote"]), str(e["fix"])) >= 0.4:      # sửa lỗi phải giữ phần lớn chữ, không viết lại ý
            errors.append({"quote": str(e["quote"]).strip()[:200], "fix": str(e["fix"]).strip()[:200],
                           "why": str(e.get("why") or "").strip()[:240]})
    flu, flu_why = fluency_band(m, kind)
    fc = half((coh + flu) / 2)
    pr = pron_band(m)
    clean = lambda xs: [str(x).strip()[:500] for x in (xs or []) if str(x).strip()][:3]
    return {"criteria": {"fc": fc, "lr": lex, "gra": gra, "pron": pr},
            "parts": {"coherence": coh, "fluency": flu, "fluencyWhy": flu_why},
            "band": ielts_round((fc + lex + gra + pr) / 4),
            "relevance": rel, "short": short, "errors": errors[:6],
            "good": clean(res.get("good")), "tips": clean(res.get("tips")),
            "improved": str(res.get("improved") or "").strip()[:1800],
            "model": str(res.get("model") or "").strip()[:2000], "llm": llm.last_model}


def grade_test(llm, data: dict, answers: list) -> dict:
    """Gộp band cả bài thi thử từ lần trả lời ĐẦU của mỗi câu (Part 2 tính gấp đôi) + nhận xét tổng."""
    first = {}
    for a in answers:
        if a.get("result") and a["qId"] not in first:
            first[a["qId"]] = a
    qmap = {q["id"]: q for q in data["questions"]}
    if not first:
        raise ValueError("Chưa có câu trả lời nào được chấm.")
    tot, wsum = {"fc": 0.0, "lr": 0.0, "gra": 0.0, "pron": 0.0}, 0.0
    for qid, a in first.items():
        w = 2.0 if qmap.get(qid, {}).get("kind") == "p2" else 1.0
        wsum += w
        for k in tot:
            tot[k] += a["result"]["criteria"][k] * w
    crit = {k: half(v / wsum) for k, v in tot.items()}
    missing = [q["id"] for q in data["questions"] if q["id"] not in first]
    lines = []
    for qid, a in sorted(first.items()):
        q = qmap.get(qid, {})
        lines.append(f"[Part {q.get('part')}] Q: {q.get('text')}\nA: {a['transcript'][:900]}")
    try:
        s = llm.json([
            {"role": "system", "content": "You are an experienced IELTS Speaking examiner. Return ONLY valid JSON, Vietnamese text."},
            {"role": "user", "content": f"""Here is a full IELTS Speaking mock test (automatic transcripts).
{chr(10).join(lines)}

Criterion bands already computed: Fluency&Coherence {crit['fc']}, Lexical {crit['lr']}, Grammar {crit['gra']}, Pronunciation (estimated) {crit['pron']}.
Write feedback consistent with those bands (do not state other band numbers):
{{"summary": "2-3 câu nhận xét chung", "strengths": ["..."], "priorities": ["3 việc quan trọng nhất cần luyện, mỗi việc 1-2 câu ngắn, có ví dụ từ bài"]}}"""},
        ], temperature=0.3, max_tokens=1200)
    except Exception:
        s = {}
    return {"criteria": crit, "band": ielts_round(sum(crit.values()) / 4), "answered": len(first),
            "missing": missing, "summary": str(s.get("summary") or "")[:800],
            "strengths": [str(x)[:600] for x in (s.get("strengths") or [])][:3],
            "priorities": [str(x)[:700] for x in (s.get("priorities") or [])][:3]}


def clean_silences(raw, duration: float) -> list:
    out = []
    for x in (raw or [])[:400]:
        try:
            a, b = float(x[0]), float(x[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 0 <= a < b <= duration + 1 and b - a >= 0.3:
            out.append((round(a, 2), round(b, 2)))
    return sorted(out)
