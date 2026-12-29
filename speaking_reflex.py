"""Luyện phản xạ và tốc độ nói, bổ sung cho Luyện Speaking IELTS (speaking_practice.py).

Lưu chung bảng speaking_sets / speaking_answers, phân biệt bằng mode:
  quick     — Hỏi nhanh, đáp ngay: 9 câu kiểu Part 1, nghe xong máy tự ghi âm, 20 giây mỗi câu.
              Code đo độ trễ (bao lâu mới nói từ đầu tiên), tốc độ, chỗ ngắt; hết lượt AI nhận xét cả lượt.
  minute    — Nói 1 phút không dừng: 3 chủ đề, 10 giây chuẩn bị, nói đủ 60 giây; AI chấm ngay từng lượt.
  translate — Phản xạ diễn đạt: 10 câu tiếng Việt kiểu văn nói, phải nói ngay câu tiếng Anh (12 giây);
              hết lượt AI so ý và độ tự nhiên với câu mẫu.
  pace      — Đọc to bấm tốc độ: đọc to 1 đoạn văn nói, đo số từ/phút so với tốc độ mục tiêu,
              từ đọc sót / sai và chỗ ngập ngừng giữa câu (so khớp bằng code, không cần AI).
"""
from __future__ import annotations

import asyncio
import difflib
import random
import re
import uuid

import listening_practice as lp
import speaking_practice as sp

MODES = ("quick", "minute", "translate", "pace")
LIMIT = {"quick": 20, "minute": 60, "translate": 12}
LEVELS = {
    "easy": "band 5.5-6: common everyday vocabulary, short clear sentences",
    "medium": "band 6.5-7: some less common words and collocations, a mix of simple and complex sentences",
    "hard": "band 7.5-8: natural idiomatic phrasing, less common vocabulary, varied complex structures",
}
PACE_WPM = (110, 130, 150, 170)     # tốc độ mục tiêu chọn được; người bản xứ nói chuyện ~150–170 từ/phút
EDGE_BASE_WPM = 165                 # tốc độ mặc định của giọng edge-tts (đo xấp xỉ) — để đọc mẫu đúng tốc độ mục tiêu


def _clean(s, n=400) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


# ─── Sinh đề ─────────────────────────────────────────────────────────────────

def _gen_quick(llm, topic_hint: str) -> list:
    topics = random.sample(sp.OTHER_P1_TOPICS, 3)
    hint = f" If natural, relate one topic to: {topic_hint}." if topic_hint else ""
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Speaking examiner. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write 9 rapid-fire IELTS Speaking Part 1 questions, 3 for each topic {topics}.{hint}
Mix the forms a real examiner uses: "Do you…?", "Why…?", "Do you prefer X or Y?", "How often…?", "What kind of…?",
"Has … changed since you were a child?". Short, natural, one question each (no "and" joining two questions).
Return JSON: {{"questions": [{{"topic": "...", "text": "...?"}}]}}"""},
    ], temperature=0.85, max_tokens=900)
    out = []
    for q in data.get("questions") or []:
        t = _clean((q or {}).get("text"), 200)
        if t.endswith("?"):
            out.append({"kind": "quick", "text": t, "topic": _clean((q or {}).get("topic"), 60)})
    if len(out) < 5:
        raise ValueError("AI sinh thiếu câu hỏi, vui lòng tạo lại.")
    return out[:9]


def _gen_minute(llm, topic_hint: str) -> list:
    themes = random.sample(sp.CUE_THEMES, 3)
    if topic_hint:
        themes[0] = topic_hint
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Speaking teacher. Return ONLY valid JSON."},
        {"role": "user", "content": f"""For each theme {themes}, write a one-minute speaking task:
"text": one prompt starting with "Talk about …" (natural, personal), and "hints": 3 very short idea prompts
(2-5 words each, e.g. "when it happened", "who was there", "why it mattered").
Return JSON: {{"tasks": [{{"text": "Talk about ...", "hints": ["...", "...", "..."]}}]}}"""},
    ], temperature=0.7, max_tokens=900)
    out = []
    for t in data.get("tasks") or []:
        text = _clean((t or {}).get("text"), 200)
        if text:
            out.append({"kind": "minute", "text": text.rstrip(".") + ".",
                        "hints": [_clean(h, 60) for h in (t or {}).get("hints") or [] if _clean(h)][:3]})
    if not out:
        raise ValueError("AI sinh thiếu chủ đề, vui lòng tạo lại.")
    return out[:3]


def _gen_translate(llm, level: str, topic_hint: str) -> list:
    hint = f" Related to: {topic_hint}." if topic_hint else " Topics: daily life, work/study, opinions, past experiences, plans."
    data = llm.json([
        {"role": "system", "content": "You are a bilingual Vietnamese–English speaking coach. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write 10 short things a Vietnamese learner might want to SAY in an IELTS Speaking test,
level {LEVELS[level]}.{hint}
Each item: "vi" = the idea in natural spoken Vietnamese (one sentence, 8-20 words, how a Vietnamese person would really say it);
"en" = 2 natural spoken English ways to say it (contractions OK, not word-for-word translation);
"focus" = the useful English pattern or phrase it trains (e.g. "used to + V", "It depends on…", "I'd rather…").
Vary the patterns: opinions, comparisons, habits, past experiences, hypotheticals, preferences.
Return JSON: {{"items": [{{"vi": "...", "en": ["...", "..."], "focus": "..."}}]}}"""},
    ], temperature=0.8, max_tokens=2000)
    out = []
    for it in data.get("items") or []:
        vi = _clean((it or {}).get("vi"), 220)
        en = [_clean(x, 220) for x in (it or {}).get("en") or [] if _clean(x)][:2]
        if vi and en:
            out.append({"kind": "translate", "text": vi, "models": en, "focus": _clean((it or {}).get("focus"), 80)})
    if len(out) < 5:
        raise ValueError("AI sinh thiếu câu, vui lòng tạo lại.")
    return out[:10]


def _gen_pace(llm, level: str, topic_hint: str) -> list:
    theme = topic_hint or random.choice(sp.CUE_THEMES)
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Speaking teacher. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write a short spoken text for read-aloud speed practice: a natural first-person answer
about "{theme}" as a candidate would say it in IELTS Speaking Part 2, level {LEVELS[level]}.
120-160 words, 7-10 sentences, spoken style (contractions, discourse markers like "Well," "Actually,"), no lists,
no headings, no quotation marks, no numbers written as digits.
Return JSON: {{"title": "short title", "text": "..."}}"""},
    ], temperature=0.8, max_tokens=800)
    text = _clean(data.get("text"), 1500)
    if len(text.split()) < 70:
        raise ValueError("AI viết đoạn văn quá ngắn, vui lòng tạo lại.")
    return [{"kind": "pace", "text": text, "title": _clean(data.get("title") or theme, 80)}]


async def _render(data: dict) -> None:
    """Giám khảo đọc câu hỏi (quick, minute); pace: đọc mẫu cả đoạn đúng tốc độ mục tiêu."""
    sem = asyncio.Semaphore(5)
    d = sp.set_dir(data)
    d.mkdir(parents=True, exist_ok=True)
    voice = data["examiner"]
    gender = sp._GENDER.get(voice, "female")

    async def one(q):
        if q["kind"] == "translate":
            return
        if q["kind"] == "pace":
            # Mỗi giọng edge-tts có tốc độ gốc khác nhau (~165-180 từ/phút) → thu 1 lần, đo, chỉnh rate rồi thu lại
            n = len(q["text"].split())
            base = EDGE_BASE_WPM
            for _ in range(2):
                pct = max(-50, min(50, round((data["targetWpm"] / base - 1) * 100)))
                speech = await lp._speak(lp._say(q["text"]), voice, gender, f"{pct:+d}%", sem)
                got = n / max(1.0, len(speech) / lp.SAMPLE_RATE) * 60
                if abs(got / data["targetWpm"] - 1) <= 0.05:
                    break
                base = got / (1 + pct / 100)        # tốc độ gốc thật của giọng này
            q["modelWpm"] = round(got)
        else:
            speech = await lp._speak(lp._say(q["text"]), voice, gender, "-3%", sem)
        pcm = lp._silence(0.2)
        pcm.extend(speech)
        pcm.extend(lp._silence(0.2))
        (d / f"q{q['id']}.mp3").write_bytes(lp._encode_mp3(pcm))
        q["duration"] = round(len(pcm) / lp.SAMPLE_RATE, 1)

    await asyncio.gather(*(one(q) for q in data["questions"]))


def generate(llm, mode: str, level: str = "medium", topic_hint: str = "", target_wpm: int = 140) -> dict:
    mode = mode if mode in MODES else "quick"
    level = level if level in LEVELS else "medium"
    topic_hint = _clean(topic_hint, 120)
    target = min(PACE_WPM, key=lambda w: abs(w - int(target_wpm or 140)))
    qs = {"quick": lambda: _gen_quick(llm, topic_hint), "minute": lambda: _gen_minute(llm, topic_hint),
          "translate": lambda: _gen_translate(llm, level, topic_hint), "pace": lambda: _gen_pace(llm, level, topic_hint)}[mode]()
    for i, q in enumerate(qs, 1):
        q["id"] = i
        q["part"] = 0
        q["limit"] = LIMIT.get(mode) or max(60, round(len(q["text"].split()) / target * 60 * 1.8))
    data = {"mode": mode, "part": 0, "level": level, "topic": topic_hint, "theme": "",
            "targetWpm": target if mode == "pace" else None,
            "examiner": random.choice(sp.EXAMINERS), "dir": uuid.uuid4().hex, "questions": qs, "model": llm.last_model}
    if mode == "pace":
        data["theme"] = qs[0]["title"]
    elif mode == "minute":
        data["theme"] = qs[0]["text"]
    asyncio.run(_render(data))
    return data


# ─── Chấm từng lần nói ──────────────────────────────────────────────────────

def _latency(stt: dict, silences: list | None = None) -> float | None:
    """Bao lâu sau khi bắt đầu ghi âm mới nói TỪ CÓ NGHĨA đầu tiên (um/uh không tính là đã trả lời).
    Timestamp đầu của Whisper hay bị kéo về 0 → lấy thêm đoạn lặng đầu đo từ âm lượng (client), chọn giá trị lớn hơn."""
    first = None
    for w in stt.get("words") or []:
        n = sp._norm(w.get("word", ""))
        if n and n.strip("-") not in sp.FILLERS:
            first = float(w["start"]); break
    if first is None:
        return None
    lead = 0.0
    if silences and float(silences[0][0]) <= 0.15:
        lead = float(silences[0][1])
    return round(max(first, lead), 1)


def _pace_check(text: str, stt: dict, target: int) -> dict:
    """So khớp từng từ của đoạn văn với lời đọc: đọc sót/sai, chỗ ngập ngừng giữa câu, tốc độ so với mục tiêu."""
    ref = re.findall(r"\S+", text)
    ref_n = [sp._norm(w) for w in ref]
    words = [w for w in stt.get("words") or [] if sp._norm(w.get("word", "")) and
             sp._norm(w["word"]).strip("-") not in sp.FILLERS]
    hyp_n = [sp._norm(w["word"]) for w in words]
    status = ["miss"] * len(ref)
    at = [None] * len(ref)               # ref index → chỉ số từ đọc được
    sm = difflib.SequenceMatcher(a=ref_n, b=hyp_n, autojunk=False)
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            status[a + k], at[a + k] = "ok", b + k
    # chỗ ngập ngừng: dừng ≥ 0.6 s trước một từ KHÔNG đứng sau dấu câu
    hes = 0
    for i in range(1, len(ref)):
        if status[i] != "ok" or status[i - 1] != "ok" or ref[i - 1][-1:] in ".,;:!?—":
            continue
        gap = float(words[at[i]]["start"]) - float(words[at[i - 1]]["end"])
        if gap >= 0.6:
            status[i] = "pause"
            hes += 1
    ok = sum(s != "miss" for s in status)
    span = (float(words[-1]["end"]) - float(words[0]["start"])) if words else 0
    wpm = round(len(words) / span * 60) if span > 1 else 0
    diff = (wpm - target) / target if target else 0
    verdict = "ok" if abs(diff) <= 0.1 else ("slow" if diff < 0 else "fast")
    return {"wpm": wpm, "target": target, "verdict": verdict, "accuracy": round(ok / max(1, len(ref)) * 100),
            "missed": sum(s == "miss" for s in status), "hesitations": hes, "status": status,
            "seconds": round(span, 1)}


def _grade_minute(llm, q: dict, transcript: str, m: dict) -> dict:
    res = llm.json([
        {"role": "system", "content": "You are an IELTS Speaking teacher of Vietnamese learners. Return ONLY valid JSON. "
                                      "Comments in Vietnamese, corrections in English."},
        {"role": "user", "content": f"""A student talked for one minute without stopping.
TASK: {q['text']}  (idea prompts: {', '.join(q.get('hints') or [])})
TRANSCRIPT (speech-to-text, [pause Xs] marks silences): {sp._transcript_marked(m)}
They spoke {m['speech']:.0f} seconds, {m['words']} words.

Give feedback on keeping going for a full minute: did they develop ideas (examples, reasons, details) or run out?
"extend": 3 concrete ways THEY could have extended THEIR talk (Vietnamese, each with a useful English phrase in brackets).
"errors": up to 4 real language mistakes, "quote" copied exactly from the transcript (3-12 words), "fix" minimal correction, "why" short Vietnamese.
"better": the student's own talk rewritten fluently at band 7.5 (same ideas, ~140-170 words, natural spoken style).
"comment": 1-2 Vietnamese sentences overall.
"onTopic": false only if the talk is mostly NOT about the task.
Return JSON: {{"onTopic": true, "comment": "...", "extend": ["..."], "errors": [{{"quote": "...", "fix": "...", "why": "..."}}], "better": "..."}}"""},
    ], temperature=0.3, max_tokens=1800)
    errors = []
    for e in res.get("errors") or []:
        if isinstance(e, dict) and sp._in(str(e.get("quote", "")), transcript) and _clean(e.get("fix")) \
                and _clean(e.get("fix")).lower() != _clean(e.get("quote")).lower() and sp._kept(str(e["quote"]), str(e["fix"])) >= 0.4:
            errors.append({"quote": _clean(e["quote"], 200), "fix": _clean(e["fix"], 200), "why": _clean(e.get("why"), 240)})
    return {"onTopic": res.get("onTopic") is not False, "comment": _clean(res.get("comment"), 500), "extend": [_clean(x, 300) for x in res.get("extend") or [] if _clean(x)][:3],
            "errors": errors[:4], "model": _clean(res.get("better"), 1800), "llm": llm.last_model}


def evaluate(llm, data: dict, q: dict, stt: dict, silences: list) -> tuple[dict, dict]:
    """1 lần nói → (metrics, result). quick/translate: chỉ số do code đo, AI nhận xét lúc kết thúc lượt."""
    kind = q["kind"]
    m = sp.speech_metrics(stt, kind, silences)
    if m.get("empty"):
        raise ValueError("Không nghe thấy gì — hãy nói gần micro hơn.")
    m["latency"] = _latency(stt, silences)
    transcript = " ".join(str(stt.get("text") or "").split())
    if kind == "pace":
        return m, {"pace": _pace_check(q["text"], stt, data.get("targetWpm") or 140)}
    if kind == "translate":
        return m, {"latency": m["latency"]}
    flu, why = sp.fluency_band(m, kind)
    out = {"fluency": flu, "fluencyWhy": why, "latency": m["latency"], "band": flu}
    if kind == "minute":
        out.update(_grade_minute(llm, q, transcript, m))
        b = flu
        if m["speech"] < 50:          # mục tiêu chính: nói đủ 1 phút — thiếu thời gian trừ nặng hơn
            b = min(b, 9.0 - (50 - m["speech"]) / 50 * 5)
        if not out["onTopic"]:
            b = min(b, 5.0)
            out["fluencyWhy"] = out["fluencyWhy"] + ["nói lạc đề"]
        out["band"] = max(3.0, sp.half(b))
    return m, out


# ─── Tổng kết lượt (quick, translate) ───────────────────────────────────────

def grade_set(llm, data: dict, answers: list) -> dict:
    last = {}
    for a in answers:                 # lần nói gần nhất của mỗi câu
        last[a["qId"]] = a
    qs = [q for q in data["questions"] if q["id"] in last]
    if not qs:
        raise ValueError("Chưa trả lời câu nào.")
    mode = data["mode"]
    lines = []
    for q in qs:
        a = last[q["id"]]
        if mode == "translate":
            lines.append(f'{q["id"]}. VIETNAMESE: {q["text"]}\n   SAMPLE: {" / ".join(q["models"])}\n   STUDENT SAID: {a["transcript"]}')
        else:
            lines.append(f'{q["id"]}. QUESTION: {q["text"]}\n   STUDENT SAID: {a["transcript"]}')
    if mode == "translate":
        task = """For each item judge the student's spoken English against the Vietnamese meaning (the samples are only
examples — other natural wordings are fine). "meaning": "ok" (same idea), "partial" (part missing or changed) or "wrong".
"fix": the student's sentence corrected with minimal changes so it is correct and natural (keep their words where possible).
"note": one short Vietnamese note on the key point (grammar, word choice, more natural phrase)."""
        item = '{"id": 1, "meaning": "ok", "fix": "...", "note": "..."}'
    else:
        task = """These are rapid-fire answers (about 20 seconds each). For each: "relevant": true/false (does it answer the question);
"better": a natural band-7.5 answer of 1-2 sentences that keeps the student's idea; "note": one short Vietnamese tip
(e.g. answer directly first, add a reason, a more natural phrase)."""
        item = '{"id": 1, "relevant": true, "better": "...", "note": "..."}'
    res = llm.json([
        {"role": "system", "content": "You are an IELTS Speaking coach for Vietnamese learners. Return ONLY valid JSON. "
                                      "Notes in Vietnamese, English for corrections."},
        {"role": "user", "content": f"""{task}
Transcripts come from speech-to-text: ignore punctuation and capitalisation.

{chr(10).join(lines)}

Also "summary": 2 Vietnamese sentences on the student's reflexes overall, and "tips": 3 short Vietnamese tips.
Return JSON: {{"items": [{item}], "summary": "...", "tips": ["..."]}}"""},
    ], temperature=0.2, max_tokens=3000)
    items = {}
    for it in res.get("items") or []:
        try:
            qid = int((it or {}).get("id"))
        except (TypeError, ValueError):
            continue
        if qid not in last:
            continue
        if mode == "translate":
            mean = it.get("meaning") if it.get("meaning") in ("ok", "partial", "wrong") else "partial"
            items[qid] = {"meaning": mean, "fix": _clean(it.get("fix"), 300), "note": _clean(it.get("note"), 300)}
        else:
            items[qid] = {"relevant": bool(it.get("relevant", True)), "better": _clean(it.get("better"), 400),
                          "note": _clean(it.get("note"), 300)}
    lat = [last[q["id"]]["metrics"].get("latency") for q in qs]
    lat = [x for x in lat if x is not None]
    wpm = [last[q["id"]]["metrics"].get("wpm") for q in qs if last[q["id"]]["metrics"].get("wpm")]
    stats = {"answered": len(qs), "total": len(data["questions"]),
             "avgLatency": round(sum(lat) / len(lat), 1) if lat else None,
             "fast": sum(1 for x in lat if x <= 2.0),          # bắt đầu nói trong 2 giây
             "avgWpm": round(sum(wpm) / len(wpm)) if wpm else None}
    if mode == "translate":
        stats["correct"] = sum(1 for v in items.values() if v["meaning"] == "ok")
    else:
        stats["relevant"] = sum(1 for v in items.values() if v["relevant"])
        fl = [last[q["id"]]["result"].get("fluency") for q in qs if (last[q["id"]].get("result") or {}).get("fluency")]
        stats["fluency"] = sp.half(sum(fl) / len(fl)) if fl else None
    return {"items": {str(k): v for k, v in items.items()}, "stats": stats, "summary": _clean(res.get("summary"), 600),
            "tips": [_clean(x, 300) for x in res.get("tips") or [] if _clean(x)][:3], "llm": llm.last_model}
