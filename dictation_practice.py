"""Bé luyện chép chính tả: nghe 1 câu → gõ lại đúng từng chữ.

Mỗi bộ 10 câu, 4 mức Band 5 → 8. Code quyết định độ dài câu, tốc độ đọc, giọng và số lần nghe;
AI chỉ viết câu (đúng độ dài đã định) kèm bản dịch và các chỗ dễ nghe nhầm.
Chấm hoàn toàn bằng code, so từng từ: không tính hoa/thường, dấu câu; chấp nhận chính tả Anh/Mỹ
(organise/organize, colour/color), số viết bằng chữ hoặc chữ số (15 = fifteen), dạng viết tắt
(it's = it is). Câu gốc chỉ hiện ra sau khi đã nộp câu đó.
"""
from __future__ import annotations

import asyncio
import difflib
import random
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import listening_practice as lp

AUDIO_DIR = lp.AUDIO_DIR / "dictation"
SET_SIZE = 10

LEVELS = {
    "b5": {"label": "Band 5", "desc": "Câu ngắn 6–10 từ, từ thông dụng, đọc chậm, nghe 4 lần",
           "words": (6, 10), "rate": "-12%", "plays": 4, "slow": True,
           "voices": ["en-GB-SoniaNeural", "en-GB-RyanNeural", "en-US-JennyNeural", "en-US-GuyNeural"],
           "style": "everyday situations (shopping, travel, school, family); very common words; simple present/past; "
                    "one clause; at most one simple number or day/month"},
    "b6": {"label": "Band 6", "desc": "10–15 từ, có số, ngày tháng, tên riêng, nghe 3 lần",
           "words": (10, 15), "rate": "-5%", "plays": 3, "slow": True,
           "voices": ["en-GB-SoniaNeural", "en-GB-RyanNeural", "en-GB-LibbyNeural", "en-AU-NatashaNeural",
                      "en-US-JennyNeural", "en-AU-WilliamNeural"],
           "style": "IELTS Part 1-2 style information (bookings, prices, times, addresses, facilities); "
                    "include numbers, dates or times in about half the sentences; common collocations"},
    "b7": {"label": "Band 7", "desc": "14–20 từ, từ học thuật, nối âm tự nhiên, nhiều giọng, nghe 3 lần",
           "words": (14, 20), "rate": "+0%", "plays": 3, "slow": False,
           "voices": [v for g in lp.VOICES.values() for v in g],
           "style": "IELTS Part 3-4 style (university discussions, lectures); academic vocabulary; a subordinate clause; "
                    "weak forms and linking (of the, would have, has been) that are easy to mishear"},
    "b8": {"label": "Band 8", "desc": "18–28 từ, từ ít gặp, câu phức, đọc nhanh, nghe 2 lần",
           "words": (18, 28), "rate": "+8%", "plays": 2, "slow": False,
           "voices": [v for g in lp.VOICES.values() for v in g],
           "style": "IELTS Part 4 lecture style; dense lower-frequency academic vocabulary; complex structure "
                    "(participle clauses, passives, inversion); contractions and connected speech; plural -s and "
                    "past -ed endings that are hard to hear"},
}
DEFAULT_LEVEL = "b6"


# ─── So khớp từng từ ─────────────────────────────────────────────────────────

_CONTRACT = {
    "it's": "it is", "that's": "that is", "there's": "there is", "what's": "what is", "he's": "he is",
    "she's": "she is", "i'm": "i am", "you're": "you are", "we're": "we are", "they're": "they are",
    "i've": "i have", "you've": "you have", "we've": "we have", "they've": "they have", "i'll": "i will",
    "you'll": "you will", "we'll": "we will", "they'll": "they will", "it'll": "it will", "i'd": "i would",
    "you'd": "you would", "we'd": "we would", "they'd": "they would", "don't": "do not", "doesn't": "does not",
    "didn't": "did not", "can't": "cannot", "won't": "will not", "isn't": "is not", "aren't": "are not",
    "wasn't": "was not", "weren't": "were not", "hasn't": "has not", "haven't": "have not", "hadn't": "had not",
    "wouldn't": "would not", "shouldn't": "should not", "couldn't": "could not", "let's": "let us",
}
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen " \
        "seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _num_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " and " + _num_words(n % 100))
    if n < 10000:
        return _num_words(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + _num_words(n % 1000))
    return str(n)


_ORDINAL = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth",
            "nine": "ninth", "twelve": "twelfth"}


def _tokens(text: str) -> list[str]:
    """Chuẩn hoá để so: thường hoá, bỏ dấu câu, mở dạng viết tắt, số → chữ, 'percent' gộp."""
    t = (text or "").lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"(\d),(\d{3})", r"\1\2", t)                 # 1,500 → 1500
    t = t.replace("%", " percent ").replace("per cent", "percent")
    t = re.sub(r"£\s?(\d+)", r"\1 pounds", t)
    t = re.sub(r"\$\s?(\d+)", r"\1 dollars", t)
    t = re.sub(r"\b(\d+)(st|nd|rd|th)\b", r"\1th", t)       # 21st → 21th (so với twenty-first bên dưới)
    words = re.findall(r"[a-z0-9]+(?:'[a-z]+)?", t.replace("-", " "))
    out = []
    for w in words:
        if w in _CONTRACT:
            out += _CONTRACT[w].split()
        elif w.isdigit() and len(w) <= 4:
            out += _num_words(int(w)).replace(" and ", " ").split()
        elif re.fullmatch(r"\d+th", w):
            n = int(w[:-2])
            base = _num_words(n).replace(" and ", " ").split()
            out += base[:-1] + [_ORDINAL.get(base[-1], re.sub(r"y$", "ie", base[-1]) + "th")]
        else:
            out.append(w)
    return out


def _spell_key(w: str) -> str:
    """Khóa so chính tả: Anh/Mỹ coi như nhau (organise/organize, colour/color, centre/center,
    travelled/traveled, programme/program, analyse/analyze)."""
    w = {"programme": "program", "programmes": "programs",
         "catalogue": "catalog", "dialogue": "dialog", "grey": "gray", "cheque": "check", "tyre": "tire",
         "benefitted": "benefited", "benefitting": "benefiting", "focussed": "focused", "focussing": "focusing"}.get(w, w)
    w = re.sub(r"is(e|es|ed|ing|ation|ations)$", r"iz\1", w)
    w = re.sub(r"ys(e|es|ed|ing)$", r"yz\1", w)
    w = re.sub(r"our(s|ed|ing|ful|ite)?$", r"or\1", w) if len(w) > 4 and w not in ("hour", "hours", "four", "pour", "your", "tour", "tours", "flour") else w
    w = re.sub(r"([^aeiou])tre(s)?$", r"\1ter\2", w)
    w = re.sub(r"([aeiou])ll(ed|ing|er|ers)$", r"\1l\2", w)
    return w


def _edit(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 9
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _kind(ref: str, got: str) -> str:
    """ending: thiếu/thừa đuôi -s/-es/-ed/-d (lỗi nghe hay gặp nhất); spelling: sai 1–2 chữ; mishear: nghe ra từ khác."""
    long, short = (ref, got) if len(ref) > len(got) else (got, ref)
    if long.startswith(short) and long[len(short):] in ("s", "es", "d", "ed", "'s"):
        return "ending"
    return "spelling" if _edit(ref, got) <= 2 else "mishear"


def check(reference: str, answer: str) -> dict:
    """So từng từ (sau chuẩn hoá). ops: ok / wrong (gõ sai: chính tả hoặc nghe nhầm) / missing / extra.
    Điểm = số từ đúng / số từ của câu gốc (từ thừa trừ thêm)."""
    ref_raw = re.findall(r"\S+", reference)
    ref_d, ans_d = _tokens(reference), _tokens(answer)          # để hiển thị
    ref, ans = [_spell_key(w) for w in ref_d], [_spell_key(w) for w in ans_d]   # để so (Anh = Mỹ…)
    sm = difflib.SequenceMatcher(a=ref, b=ans, autojunk=False)
    ops, correct, extra = [], 0, 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            ops += [{"op": "ok", "word": w} for w in ref_d[i1:i2]]
            correct += i2 - i1
            continue
        r, a = ref_d[i1:i2], ans_d[j1:j2]
        k = min(len(r), len(a))
        for x, y in zip(r[:k], a[:k]):
            ops.append({"op": "wrong", "word": x, "given": y, "kind": _kind(_spell_key(x), _spell_key(y))})
        ops += [{"op": "missing", "word": x} for x in r[k:]]
        ops += [{"op": "extra", "given": y} for y in a[k:]]
        extra += len(a[k:])
    total = len(ref) or 1
    score = max(0.0, (correct - 0.5 * extra) / total)
    return {"ops": ops, "correct": correct, "total": len(ref), "extra": extra,
            "accuracy": round(100 * score), "perfect": correct == len(ref) and extra == 0,
            "spelling": sum(1 for o in ops if o.get("kind") == "spelling"),
            "ending": sum(1 for o in ops if o.get("kind") == "ending"),
            "mishear": sum(1 for o in ops if o.get("kind") == "mishear") + sum(1 for o in ops if o["op"] == "missing"),
            "refWords": len(ref_raw)}


# ─── Sinh bộ câu ─────────────────────────────────────────────────────────────

def _count(s: str) -> int:
    return len(re.findall(r"[A-Za-z0-9£$%]+(?:['’-][A-Za-z0-9]+)*", s))


TOPICS = ["travel and transport", "shopping and money", "health and fitness", "education and university life",
          "work and careers", "the environment", "technology", "food and cooking", "housing and neighbourhoods",
          "sport and leisure", "science and research", "history and museums", "media and news", "animals and nature",
          "cities and urban planning", "language and culture", "energy", "psychology and behaviour"]


def _gen(llm, level: str, topic: str, n: int) -> list:
    lv = LEVELS[level]
    lo, hi = lv["words"]
    data = llm.json([
        {"role": "system", "content": "You write English dictation exercises for Vietnamese IELTS learners. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write {n} different English sentences for a dictation exercise ({lv['label']} level).
Each sentence: EXACTLY {lo}-{hi} words. Style: {lv['style']}.
{f'Topic: {topic}.' if topic else 'One sentence per topic, in this order: ' + ', '.join(random.sample(TOPICS, n)) + '.'}
Sentences must be natural spoken English that someone would actually say, correctly spelt (British spelling), fully punctuated.
Write numbers as digits (15, 2024, £4.50, 8.30). Do not use abbreviations other than common contractions.

For each sentence also give:
- "vietnamese": a natural Vietnamese translation;
- "tricky": 1-3 words or chunks from the sentence that learners typically mishear or misspell, each with a short
  Vietnamese "why" (weak form, linking, silent letter, -ed/-s ending, homophone, double consonant…).

Return JSON: {{"items": [{{"text": "...", "vietnamese": "...", "tricky": [{{"chunk": "...", "why": "..."}}]}}]}}"""},
    ], temperature=0.9, max_tokens=3000)
    out = []
    for x in data.get("items") or []:
        if not isinstance(x, dict):
            continue
        text = re.sub(r"\s+", " ", str(x.get("text") or "")).strip()
        if not text or not (lo - 1 <= _count(text) <= hi + 2):
            continue
        tricky = [{"chunk": str(t.get("chunk") or "")[:60], "why": str(t.get("why") or "")[:200]}
                  for t in (x.get("tricky") or []) if isinstance(t, dict) and str(t.get("chunk") or "").lower() in text.lower()]
        out.append({"text": text, "vietnamese": str(x.get("vietnamese") or "")[:400], "tricky": tricky[:3]})
    return out


def generate(llm, level: str = DEFAULT_LEVEL, topic: str = "") -> dict:
    level = level if level in LEVELS else DEFAULT_LEVEL
    topic = (topic or "").strip()[:120]
    # câu dài thì model hay dừng sớm (xin 12 trả 4) → 3 lượt × 4 câu chạy song song
    def batch(n):
        try:
            return _gen(llm, level, topic, n)
        except Exception:
            return []
    with ThreadPoolExecutor(3) as ex:
        items = [x for b in ex.map(batch, [4, 4, 4]) for x in b]
    if len(items) < SET_SIZE:                     # câu lệch độ dài bị loại → xin thêm 1 lần
        items += batch(SET_SIZE - len(items) + 2)
    seen, uniq = set(), []
    for it in items:
        k = it["text"].lower()
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    items = uniq[:SET_SIZE]
    if len(items) < 4:
        raise ValueError("AI viết thiếu câu, vui lòng tạo lại.")
    voices = LEVELS[level]["voices"]
    for i, it in enumerate(items, 1):
        it["id"] = i
        it["voice"] = random.choice(voices)
    asyncio.run(_render(items, LEVELS[level]["rate"]))
    return {"level": level, "topic": topic, "items": items, "plays": LEVELS[level]["plays"],
            "slow": LEVELS[level]["slow"], "model": llm.last_model}


async def _render(items: list, rate: str) -> None:
    sem = asyncio.Semaphore(5)
    gender = {v: g for g, vs in lp.VOICES.items() for v in vs}

    async def one(it):
        pcm = await lp._speak(lp._say(it["text"]), it["voice"], gender.get(it["voice"], "female"), rate, sem)
        out = lp._silence(0.25)
        out.extend(pcm)
        out.extend(lp._silence(0.3))
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{uuid.uuid4().hex}.mp3"
        (AUDIO_DIR / name).write_bytes(lp._encode_mp3(out))
        it["audio"] = name
        it["duration"] = round(len(out) / lp.SAMPLE_RATE, 1)

    await asyncio.gather(*(one(it) for it in items))


def audio_path(item: dict) -> Path:
    return AUDIO_DIR / str(item.get("audio") or "_")


def audio_files(data: dict) -> list[Path]:
    return [audio_path(it) for it in data.get("items") or [] if it.get("audio")]


def public_view(data: dict, done_ids: set) -> dict:
    """Câu chưa nộp → giấu chữ, bản dịch, chỗ dễ nhầm (chỉ còn số từ để biết độ dài)."""
    items = []
    for it in data.get("items") or []:
        if it["id"] in done_ids:
            items.append({k: v for k, v in it.items() if k != "audio"})
        else:
            items.append({"id": it["id"], "duration": it.get("duration"), "words": _count(it["text"])})
    return {**data, "items": items}
