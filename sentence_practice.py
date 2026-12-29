"""Luyện viết câu: viết câu cho hay hơn (khác Writing Task — ở đây mỗi bài là 1 câu độc lập).

5 dạng: paraphrase · viết tiếp theo ngữ cảnh · nâng cấp câu · nối câu · dịch Việt → Anh.
Những gì model hay làm sai thì code quyết định / tự đo:
  - code chọn dạng bài, cấu trúc cần luyện (focus) và chủ đề cho từng câu — để model tự chọn thì
    câu nào cũng ra "Although…" / "It is undeniable that…";
  - paraphrase: code đo tỉ lệ từ chép lại từ câu gốc + cụm chép dài nhất. Model chấm "đã đổi cấu trúc"
    rất dễ dãi, nên chép nhiều thì code chặn điểm "đúng yêu cầu";
  - từ bắt buộc (từ đang ôn): code kiểm tra có dùng hay không (nhận cả dạng chia), không hỏi model.
Band 1 câu tính bằng công thức chung với Writing (writing_practice.sentence_band).
"""
from __future__ import annotations

import random
from concurrent.futures import ThreadPoolExecutor
import re

import ielts_grading as ielts
import vocab_context
import writing_practice as wp

TYPES = {
    "paraphrase": {"label": "Paraphrase", "desc": "Viết lại câu cho cùng nghĩa, đổi cả từ lẫn cấu trúc"},
    "context": {"label": "Viết theo ngữ cảnh", "desc": "Đọc đoạn văn, viết câu tiếp theo nói đúng ý được giao"},
    "upgrade": {"label": "Nâng cấp câu", "desc": "Biến một câu đơn giản (band 5) thành câu band 7+"},
    "combine": {"label": "Nối câu", "desc": "Gộp vài câu ngắn thành 1 câu phức, mạch lạc"},
    "translate": {"label": "Dịch Việt → Anh", "desc": "Diễn đạt ý tiếng Việt bằng tiếng Anh tự nhiên, không dịch từng chữ"},
}
TYPE_IDS = tuple(TYPES)

# Cấu trúc cần luyện, code gán cho từng câu (tiếng Anh cho model, tiếng Việt cho người học)
FOCUS = {
    "passive": ("the passive voice", "Câu bị động"),
    "relative": ("a relative clause (who / which / whose / where)", "Mệnh đề quan hệ"),
    "participle": ("a participle clause (V-ing / V-ed, e.g. 'Having failed…', '…, resulting in…')", "Mệnh đề phân từ"),
    "concession": ("concession (although / despite / while / even though)", "Nhượng bộ"),
    "cause": ("cause and effect language (due to, owing to, result in, lead to, stem from)", "Nguyên nhân – kết quả"),
    "conditional": ("a conditional or hypothetical structure (if / unless / provided that / were … to)", "Câu điều kiện"),
    "inversion": ("inversion for emphasis (Not only…, Rarely…, Only by…)", "Đảo ngữ"),
    "cleft": ("a cleft sentence (It is … that…, What … is…)", "Câu chẻ nhấn mạnh"),
    "nominal": ("nominalisation (e.g. 'the rise in…', 'the introduction of…')", "Danh từ hoá"),
    "comparison": ("a precise comparison (far more … than, as … as, the … the …)", "So sánh"),
    "hedging": ("hedging language (tend to, arguably, it could be argued that, are likely to)", "Nói giảm, rào đón"),
    "purpose": ("purpose language (so as to, in order that, with a view to)", "Mục đích"),
}
# combine cần cấu trúc nối được câu; inversion/cleft không hợp để dịch Việt → Anh tự nhiên
_FOCUS_FOR = {
    # câu điều kiện không hợp: mẫu tự bịa thêm điều kiện ("Unless … are regulated") → sai nghĩa gốc
    "combine": ["relative", "participle", "concession", "cause", "purpose"],
    "translate": ["passive", "relative", "concession", "cause", "conditional", "nominal", "comparison", "hedging", "purpose"],
}
SET_SIZE = 8
MAX_WORDS = 4      # số từ đang ôn tối đa lồng vào 1 bộ

_STOP = set("""a an the and or but of to in on at for with by from as is are was were be been being it its this that
these those there their they them he she his her we our you your i my not no do does did have has had can could will
would should may might must so than then such into over about also more most very which who whom whose what when where
why how all any each some many much one two""".split())


def instruction_for(item: dict) -> str:
    t, focus = item["type"], FOCUS.get(item.get("focus") or "", ("", ""))[1]
    use = f" Cố gắng dùng cấu trúc: {focus}." if focus else ""
    word = f" Bắt buộc dùng từ \"{item['word']}\"." if item.get("word") else ""
    return {
        "paraphrase": "Viết lại câu dưới đây cho cùng nghĩa. Đổi cả cấu trúc câu chứ không chỉ thay từ đồng nghĩa.",
        "context": "Đọc đoạn văn và viết MỘT câu tiếp theo nói đúng ý được giao, nối mạch với câu trước.",
        "upgrade": "Câu dưới đây đúng nhưng đơn giản (khoảng band 5). Viết lại thành câu band 7+ mà vẫn giữ ý.",
        "combine": "Gộp các câu dưới đây thành MỘT câu hoàn chỉnh, giữ đủ thông tin.",
        "translate": "Diễn đạt câu tiếng Việt dưới đây bằng tiếng Anh học thuật tự nhiên (không dịch từng chữ).",
    }[t] + use + word


# ─── Đo mức chép câu gốc (paraphrase) ─────────────────────────────────────────

def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s", "ly"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _words(s: str) -> list:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", (s or "").lower().replace("’", "'"))


def overlap(source: str, answer: str) -> dict:
    """copiedPct: % từ nội dung của câu gốc còn nguyên (theo gốc từ) trong câu trả lời.
    longestRun: cụm chép nguyên văn dài nhất (tính theo từ, kể cả hư từ)."""
    sw, aw = _words(source), _words(answer)
    content = [_stem(w) for w in sw if w not in _STOP]
    astems = {_stem(w) for w in aw}
    copied = sum(1 for w in content if w in astems)
    pct = round(100 * copied / len(content)) if content else 0
    best, best_at = 0, 0
    for i in range(len(sw)):
        for j in range(len(aw)):
            k = 0
            while i + k < len(sw) and j + k < len(aw) and sw[i + k] == aw[j + k]:
                k += 1
            if k > best:
                best, best_at = k, i
    return {"copiedPct": pct, "longestRun": best, "longestText": " ".join(sw[best_at:best_at + best]) if best >= 3 else ""}


def too_close(ov: dict) -> bool:
    return ov["copiedPct"] >= 75 or ov["longestRun"] >= 6


def uses_word(text: str, word: str) -> bool:
    """Câu có dùng từ/cụm (nhận dạng chia: plural, quá khứ, V-ing, bất quy tắc; cụm có sb/one's)."""
    toks = vocab_context._tokens(text)
    n = len(vocab_context._tokens(word))
    if not n:
        return False
    for size in range(max(1, n - 2), n + 4):
        for i in range(0, len(toks) - size + 1):
            if vocab_context._surface_ok(word, " ".join(toks[i:i + size])):
                return True
    return False


# ─── Sinh bộ bài ─────────────────────────────────────────────────────────────

def plan(types: list, words: list, n: int = SET_SIZE) -> list:
    types = [t for t in (types or []) if t in TYPES] or list(TYPE_IDS)
    seq = (types * (n // len(types) + 1))[:n]
    random.shuffle(seq)
    focus_pool = list(FOCUS)
    random.shuffle(focus_pool)
    items = []
    for i, t in enumerate(seq):
        allowed = _FOCUS_FOR.get(t, list(FOCUS))
        f = next((x for x in focus_pool if x in allowed), None) or random.choice(allowed)
        focus_pool.remove(f)
        focus_pool.append(f)          # đã dùng → xuống cuối, hết vòng mới lặp lại
        items.append({"n": i + 1, "type": t, "focus": f, "topic": random.choice(wp.TOPIC_POOL)})
    # từ đang ôn: ưu tiên dạng tự viết (ngữ cảnh / dịch / nâng cấp), mỗi câu 1 từ
    slots = [it for it in items if it["type"] in ("context", "translate", "upgrade")] + \
            [it for it in items if it["type"] == "combine"]
    for it, w in zip(slots, words[:MAX_WORDS]):
        it["word"], it["wordId"], it["wordVi"] = w["word"], w["id"], w.get("vietnamese", "")
    return items


def _spec_line(it: dict, topic_hint: str) -> str:
    t = it["type"]
    topic = topic_hint or it["topic"]
    focus = FOCUS[it["focus"]][0]
    word = f' The answer must naturally use the word/phrase "{it["word"]}" ({it.get("wordVi", "")}).' if it.get("word") else ""
    what = {
        "paraphrase": f"an academic English sentence (18-30 words) about {topic} that can be paraphrased; the model answers should use {focus}",
        "context": f"2-3 English sentences (\"context\") from an IELTS Task 2 essay about {topic}, followed by the idea of the NEXT sentence "
                   f"in Vietnamese (\"idea\") — the student writes that next sentence; it should use {focus}",
        "upgrade": f"ONE correct but plain, band-5 English sentence (not several) about {topic} (simple words, 12-22 words) "
                   f"to be upgraded to band 7-8; the model answers should use {focus}",
        "combine": f"2-3 short simple English sentences (\"parts\") about {topic} that can be combined into one sentence with {focus}",
        "translate": f"a natural Vietnamese sentence (\"source\") an IELTS student might want to write about {topic} (20-35 words in Vietnamese), "
                     f"which reads well in English with {focus}",
    }[t]
    return f'{it["n"]}. type={t}: {what}.{word}'


def _gen_batch(llm, items: list, topic_hint: str) -> dict:
    specs = "\n".join(_spec_line(it, topic_hint) for it in items)
    return llm.json([
        {"role": "system", "content": "You are an experienced IELTS Writing teacher creating sentence-writing drills for Vietnamese learners. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Create {len(items)} sentence-writing exercises, one per line below, in this exact order:
{specs}

For EVERY item give 2-3 model answers at band 7.5-8 ("references"), each using a DIFFERENT technique, natural and
concise like a real high-scoring script (do not stack rare words). Model answers must keep ALL the information of the
original / parts / Vietnamese sentence and must not add new claims. For paraphrase, model answers must change the
structure, not only swap synonyms. Each reference has a short Vietnamese "note" naming the technique used.
"hint" = 1 short Vietnamese sentence nudging the student (which part to restructure, which linker fits) without giving the answer.

Return JSON:
{{"items": [
  {{"n": 1, "source": "<the full original sentence the student works from>", "parts": ["<sentence 1>", "<sentence 2>"],
    "context": "<2-3 essay sentences>", "idea": "<Vietnamese idea of the next sentence>",
    "references": [{{"text": "...", "note": "..."}}], "hint": "..."}}
]}}
Which fields to fill: paraphrase / upgrade / translate -> "source" (a COMPLETE sentence, never the type name);
combine -> "parts"; context -> "context" + "idea". Leave the other fields as empty strings / empty arrays."""},
    ], temperature=0.8, max_tokens=3000)


def generate_set(llm, types: list, topic_hint: str = "", words: list | None = None) -> dict:
    items = plan(types, words or [])
    topic_hint = (topic_hint or "").strip()[:120]
    # 2 nửa chạy song song: 1 lần 8 câu mất ~55 s
    half = (len(items) + 1) // 2
    with ThreadPoolExecutor(2) as ex:
        futs = [ex.submit(_gen_batch, llm, b, topic_hint) for b in (items[:half], items[half:])]
    batches = []
    for f in futs:          # 1 nửa hỏng (JSON lỗi, mạng) vẫn giữ nửa kia
        try:
            batches.append(f.result())
        except Exception:
            batches.append({})
    got = {}
    for x in [x for data in batches for x in (data.get("items") or [])]:
        if isinstance(x, dict):
            try:
                got[int(x.get("n"))] = x
            except (TypeError, ValueError):
                pass
    cleaned = {}
    for it in items:
        item = _clean_item(it, got[it["n"]]) if it["n"] in got else None
        if item:
            cleaned[it["n"]] = item
    # câu hỏng (thiếu, câu gốc là tên dạng bài…) → sinh lại riêng 1 lần
    missing = [it for it in items if it["n"] not in cleaned]
    if missing:
        try:
            data = _gen_batch(llm, missing, topic_hint)
            redo = {int(x.get("n")): x for x in (data.get("items") or []) if isinstance(x, dict) and str(x.get("n", "")).isdigit()}
        except Exception:
            redo = {}
        for it in missing:
            item = _clean_item(it, redo[it["n"]]) if it["n"] in redo else None
            if item:
                cleaned[it["n"]] = item
    out = [cleaned[it["n"]] for it in items if it["n"] in cleaned]
    if len(out) < 3:
        raise ValueError("AI sinh bộ bài thiếu câu, vui lòng tạo lại.")
    for i, item in enumerate(out, 1):
        item["id"] = i
    return {"types": sorted({i["type"] for i in out}), "topic": topic_hint, "items": out, "model": llm.last_model}


def repair_set(llm, data: dict) -> list:
    """Sinh lại các câu hỏng của bộ đã lưu (câu gốc không hợp lệ), giữ nguyên id. Trả id đã sửa."""
    bad = [i for i in data.get("items", []) if i["type"] in ("paraphrase", "upgrade", "translate")
           and not source_ok(i["type"], i.get("source", ""))]
    if not bad:
        return []
    specs = [{"n": k + 1, "type": i["type"], "focus": i["focus"], "topic": random.choice(wp.TOPIC_POOL),
              **({"word": i["word"], "wordId": i["wordId"], "wordVi": i.get("wordVi", "")} if i.get("word") else {})}
             for k, i in enumerate(bad)]
    fixed = []
    for _ in range(2):
        todo = [(sp, i) for sp, i in zip(specs, bad) if i["id"] not in fixed]
        if not todo:
            break
        out = _gen_batch(llm, [sp for sp, _ in todo], data.get("topic", ""))
        got = {int(x.get("n")): x for x in (out.get("items") or []) if isinstance(x, dict) and str(x.get("n", "")).isdigit()}
        for sp, i in todo:
            new = _clean_item(sp, got[sp["n"]]) if sp["n"] in got else None
            if new:
                new["id"] = i["id"]
                i.clear()
                i.update(new)
                fixed.append(new["id"])
    return fixed


def _s(v, n=600) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def source_ok(t: str, source: str) -> bool:
    """Câu gốc phải là 1 câu thật: đủ dài, không phải tên dạng bài / chữ giữ chỗ trong khuôn JSON."""
    words = source.split()
    low = source.lower().strip(" .<>\"'")
    if low in TYPES or low.startswith(("for paraphrase", "the full original", "...")):
        return False
    return len(words) >= (10 if t == "translate" else 8)


def _clean_item(it: dict, x: dict) -> dict | None:
    t = it["type"]
    item = {"type": t, "focus": it["focus"], "focusLabel": FOCUS[it["focus"]][1],
            "source": _s(x.get("source")), "parts": [_s(p, 300) for p in (x.get("parts") or []) if _s(p)][:3],
            "context": _s(x.get("context"), 900), "idea": _s(x.get("idea"), 400), "hint": _s(x.get("hint"), 300)}
    if it.get("word"):
        item.update(word=it["word"], wordId=it["wordId"], wordVi=it.get("wordVi", ""))
    if t in ("paraphrase", "upgrade", "translate") and not source_ok(t, item["source"]):
        return None
    if t == "combine" and len(item["parts"]) < 2:
        return None
    if t == "context" and not (item["context"] and item["idea"]):
        return None
    refs = [{"text": _s(r.get("text"), 500), "note": _s(r.get("note"), 200)}
            for r in (x.get("references") or []) if isinstance(r, dict) and _s(r.get("text"))]
    # mẫu cũng phải đạt yêu cầu: có từ bắt buộc; paraphrase không chép câu gốc
    good = [r for r in refs if (not item.get("word") or uses_word(r["text"], item["word"]))
            and (t != "paraphrase" or not too_close(overlap(item["source"], r["text"])))]
    item["references"] = (good or refs)[:3]
    if not item["references"]:
        return None
    item["instruction"] = instruction_for(item)
    return item


# ─── Chấm 1 câu ──────────────────────────────────────────────────────────────

_CRITERIA = {
    "paraphrase": ('same meaning as the original — nothing important lost, added or distorted',
                   'genuinely rewritten: BOTH structure and wording changed (not just synonym swaps); see the code overlap check'),
    "context": ('expresses the required idea AND follows on logically from the context (sensible linking, no contradiction)',
                'one sentence that does what was asked and fits the essay register'),
    "upgrade": ('keeps the original idea (may add a natural detail, must not change the claim)',
                'clearly more sophisticated than the original in structure and/or vocabulary — not just decorated with rare words'),
    "combine": ('keeps ALL information from every part, with the correct logical relation between them',
                'ONE grammatical sentence, joined with an appropriate structure (not just "and … and …")'),
    "translate": ('faithful to the Vietnamese meaning',
                  'natural English a native academic writer would use, not a word-for-word translation'),
}

RANGE_TEXT = """- "range" (0-4): lexical and grammatical range AS A REAL IELTS EXAMINER SEES IT. Most sentences by intermediate learners are 1 or 2:
  4 = exceptional (band 9): precise, natural, less common vocabulary AND flexible complex structure, nothing to improve. Extremely rare.
  3 = very good (band 8): skilful, precise word choice with a well-controlled complex structure, fully natural.
  2 = good (band 7): some less common vocabulary used appropriately OR an effective complex structure, with some ordinary phrasing.
  1 = adequate (band 6): correct and clear but ordinary — common words, simple structure, or a memorised template.
  0 = limited (band 5 or below): very basic, repetitive or hard to follow.
Memorised fillers ("it is undeniable that", "in this day and age") do NOT count as range. Rare words used imprecisely LOWER range."""


def _task_text(item: dict) -> str:
    t = item["type"]
    if t == "paraphrase":
        return f"ORIGINAL SENTENCE (to paraphrase): {item['source']}"
    if t == "upgrade":
        return f"ORIGINAL PLAIN SENTENCE (to upgrade): {item['source']}"
    if t == "translate":
        return f"VIETNAMESE SENTENCE (to express in English): {item['source']}"
    if t == "combine":
        return "SENTENCES TO COMBINE:\n" + "\n".join(f"- {p}" for p in item["parts"])
    return f"CONTEXT (the student writes the NEXT sentence):\n{item['context']}\nIDEA THE NEXT SENTENCE MUST EXPRESS (Vietnamese): {item['idea']}"


def grade(llm, item: dict, text: str) -> dict:
    t = item["type"]
    meaning_def, task_def = _CRITERIA[t]
    checks_note = []
    ov = None
    if t in ("paraphrase", "upgrade"):
        ov = overlap(item["source"], text)
        checks_note.append(f"CODE OVERLAP CHECK: {ov['copiedPct']}% of the original content words were kept; longest copied run = "
                           f"{ov['longestRun']} words{(' (' + repr(ov['longestText']) + ')') if ov['longestText'] else ''}."
                           + (" This is TOO CLOSE to the original: taskFit must be at most 1." if t == "paraphrase" and too_close(ov) else ""))
    word_used = None
    if item.get("word"):
        word_used = uses_word(text, item["word"])
        checks_note.append(f'REQUIRED WORD "{item["word"]}": code check says it is {"PRESENT" if word_used else "MISSING"}.'
                           + ("" if word_used else " taskFit must be at most 1.")
                           + " If present, judge whether it is used with the right meaning and collocation.")
    focus_en = FOCUS.get(item.get("focus") or "", ("", ""))[0]
    refs = "\n".join(f"- {r['text']}" for r in item.get("references") or [])
    user = f"""You are a fair, consistent IELTS Writing examiner helping a Vietnamese learner write better sentences.
Exercise type: {TYPES[t]['label']} — {TYPES[t]['desc']}.
{_task_text(item)}
Suggested structure to practise: {focus_en} (recommended, not compulsory — a different strong structure is fine).
Model answers (for your reference only, the student need not match them):
{refs}
{chr(10).join(checks_note)}

=== STUDENT SENTENCE ===
{text}

Score on 3 criteria:
- "meaning" (0-2): {meaning_def}. 2 = fully; 1 = a minor loss or distortion; 0 = wrong or missing meaning.
- "taskFit" (0-2): {task_def}. 2 = clearly yes; 1 = partly; 0 = no.
{RANGE_TEXT}

Then list:
- "errors": ONLY LANGUAGE mistakes a strict examiner would penalise (grammar, spelling, articles, agreement, wrong word,
  unnatural collocation). Correct but differently-phrased choices are NOT errors. Empty array if none.
  Do NOT list content problems here (wrong idea, missing information, copying the original, not using the suggested
  structure or required word) — those are already scored in "meaning"/"taskFit"; explain them in "verdict" instead.
  - "error": exact substring copied character-by-character from the student sentence (1-8 words, never the whole sentence); "fix": replacement;
    "type": "grammar" | "vocab" | "coherence"; "severity": "minor" | "major"; "explain": VIETNAMESE, concrete.
- "suggestions": 0-2 optional style improvements, not errors: {{"original": exact substring, "better": "...", "explain": VIETNAMESE}}.
- "good": 0-3 short VIETNAMESE notes on what the student did well (name the structure/phrase). Empty if nothing notable.
- "corrected": the student sentence with ONLY the errors fixed.
- "better": 2 improved versions at band 7.5-8 that build on the STUDENT's own sentence (keep their idea and good parts),
  each with a Vietnamese "note" saying what was changed and why it is better.
- "verdict": 1-2 sentences in VIETNAMESE explaining the scores (do NOT state a band number — the band is calculated by code).
- "tips": 1-2 short VIETNAMESE tips to write this kind of sentence better next time.

Return ONLY JSON:
{{"checks": {{"meaning": 2, "taskFit": 1, "range": 1}}, "errors": [], "suggestions": [], "good": [], "corrected": "...",
  "better": [{{"text": "...", "note": "..."}}], "verdict": "...", "tips": []}}"""
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Writing examiner. Return ONLY valid JSON."},
        {"role": "user", "content": user},
    ], temperature=0.0, max_tokens=1800)

    ci = data.get("checks") if isinstance(data.get("checks"), dict) else {}

    def score(k, mx):
        try:
            return max(0, min(mx, int(round(float(ci.get(k, 0))))))
        except (TypeError, ValueError):
            return 0
    checks = {"meaning": score("meaning", 2), "taskFit": score("taskFit", 2), "range": score("range", 4)}
    # luật code thắng model
    if (t == "paraphrase" and ov and too_close(ov)) or word_used is False:
        checks["taskFit"] = min(checks["taskFit"], 1)
    n_words = len(text.split())
    errors = ielts.locate_corrections(text, [
        {"error": _s(e.get("error"), 200), "fix": _s(e.get("fix"), 200), "explain": _s(e.get("explain"), 400),
         "type": _s(e.get("type"), 20), "severity": "major" if e.get("severity") == "major" else "minor"}
        for e in (data.get("errors") or [])
        if isinstance(e, dict) and e.get("error") and _s(e.get("error")) != _s(e.get("fix"))
        # lỗi nội dung (cả câu / gần cả câu) đã bị tính ở meaning/taskFit — không trừ lần nữa
        and e.get("type") != "task" and len(_s(e.get("error")).split()) <= max(8, n_words * 0.6)
    ])
    return {
        "band": wp.sentence_band({"accuracy": checks["meaning"], "taskFit": checks["taskFit"], "range": checks["range"]}, errors),
        "checks": checks,
        "errors": errors,
        "suggestions": [{"original": _s(x.get("original"), 200), "better": _s(x.get("better"), 300), "explain": _s(x.get("explain"), 300)}
                        for x in (data.get("suggestions") or []) if isinstance(x, dict) and x.get("better")][:2],
        "good": [_s(g, 200) for g in (data.get("good") or []) if _s(g)][:3],
        "corrected": _s(data.get("corrected"), 800),
        "better": [{"text": _s(b.get("text"), 600), "note": _s(b.get("note"), 300)}
                   for b in (data.get("better") or []) if isinstance(b, dict) and _s(b.get("text"))][:3],
        "verdict": _s(data.get("verdict"), 600),
        "tips": [_s(x, 300) for x in (data.get("tips") or []) if _s(x)][:3],
        "overlap": ov,
        "wordUsed": word_used,
        "model": llm.last_model,
        "rubric": 1,
    }

