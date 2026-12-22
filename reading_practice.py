"""
Luyện Reading IELTS (Academic) — thử nghiệm riêng tư (cùng bộ tài khoản với Writing/Từ vựng).

  1. AI (Qwen trên GPU, xem writing_practice.LLM) viết 1 bài đọc học thuật ~800 từ,
     chia đoạn A, B, C… như đề thật.
  2. AI ra câu hỏi theo các dạng IELTS: TRUE/FALSE/NOT GIVEN, trắc nghiệm A–D,
     Matching headings, Sentence completion. MỖI câu phải kèm "evidence" — trích nguyên
     văn câu trong bài chứa đáp án. Code kiểm tra evidence có thật trong bài, đáp án
     điền từ có thật trong bài…; câu nào không qua bị loại (AI hay ra đáp án sai/bịa).
  3. Chấm bằng code (không gọi AI): so đáp án, quy đổi band ước tính theo thang 40 câu.
"""
from __future__ import annotations

import random
import re
from typing import Optional

from writing_practice import LLM

QUESTION_TYPES = {
    "tfng": "TRUE / FALSE / NOT GIVEN",
    "mcq": "Multiple choice",
    "headings": "Matching headings",
    "completion": "Sentence completion",
}
DEFAULT_TYPES = ["headings", "tfng", "mcq", "completion"]
TFNG = ("TRUE", "FALSE", "NOT GIVEN")
ROMAN = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii"]
TIME_LIMIT_MIN = 20

TOPIC_POOL = [
    "the history of a scientific discovery", "animal behaviour and ecology", "urban planning",
    "archaeology", "psychology of learning", "renewable energy technology", "the history of an invention",
    "marine biology", "linguistics and language change", "agriculture and food security",
    "space exploration", "economics of tourism", "public health history", "architecture",
    "climate science", "child development", "the history of a material (e.g. glass, paper, rubber)",
]

# Thang quy đổi IELTS Academic Reading (40 câu) → band
BAND_TABLE = [(39, 9.0), (37, 8.5), (35, 8.0), (33, 7.5), (30, 7.0), (27, 6.5), (23, 6.0),
              (19, 5.5), (15, 5.0), (13, 4.5), (10, 4.0), (8, 3.5), (6, 3.0), (4, 2.5)]


def _norm(s: str) -> str:
    s = (s or "").lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[^\w\s'%-]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def passage_text(data: dict) -> str:
    return "\n".join(p["text"] for p in data.get("paragraphs") or [])


def _in_passage(quote: str, passage_norm: str) -> bool:
    q = _norm(quote)
    return len(q) >= 8 and q in passage_norm


# ─── 1. Bài đọc ──────────────────────────────────────────────────────────────

def _gen_passage(llm: LLM, topic: str) -> dict:
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Academic Reading test writer. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write ONE IELTS Academic Reading passage about: {topic}.

Requirements:
- 750-900 words, 6-7 paragraphs, style of a passage from a real Cambridge IELTS book (popular-science / academic magazine).
- Rich in testable specific details: names of researchers, places, dates, numbers, causes and effects, contrasting opinions.
- Each paragraph has one clear main idea (so it can be matched to a heading).
- Use a band 7-8 range of academic vocabulary.

Return JSON: {{"title": "...", "topic": "short topic, 2-4 words", "paragraphs": ["paragraph 1 text", "paragraph 2 text", ...]}}"""},
    ], temperature=0.8, max_tokens=3000)
    paras = [re.sub(r"\s+", " ", str(p)).strip() for p in data.get("paragraphs") or [] if str(p).strip()]
    # Model đôi khi tự thêm "A. " đầu đoạn
    paras = [re.sub(r"^[A-H][.)]\s+", "", p) for p in paras]
    if len(paras) < 5 or sum(len(p.split()) for p in paras) < 500:
        raise ValueError("AI sinh bài đọc quá ngắn")
    return {
        "title": str(data.get("title") or topic).strip(),
        "topic": str(data.get("topic") or topic).strip(),
        "paragraphs": [{"label": chr(65 + i), "text": p} for i, p in enumerate(paras[:8])],
    }


# ─── 2. Câu hỏi ──────────────────────────────────────────────────────────────

def _passage_for_prompt(p: dict) -> str:
    return "\n\n".join(f"[{x['label']}] {x['text']}" for x in p["paragraphs"])


_SPEC = {
    "tfng": """{"type": "tfng", "questions": [{"statement": "...", "answer": "TRUE|FALSE|NOT GIVEN", "evidence": "exact quote", "explain": "..."}]}
  5 statements, mixing all three answers (at least 1 FALSE and 1 NOT GIVEN). TRUE = the passage states it; FALSE = the passage contradicts it; NOT GIVEN = the passage says nothing about it (for NOT GIVEN, "evidence" is the closest related sentence that shows the information is missing). Paraphrase — do not copy sentences from the passage.""",
    "mcq": """{"type": "mcq", "questions": [{"question": "...", "options": ["...", "...", "...", "..."], "answer": "A|B|C|D", "evidence": "exact quote", "explain": "..."}]}
  3 questions, 4 options each, exactly one correct; distractors must be plausible and mention things from the passage.""",
    "headings": """{"type": "headings", "headings": ["heading 1", "heading 2", ...], "questions": [{"paragraph": "B", "answer": 3, "evidence": "exact quote", "explain": "..."}]}
  Ask about 4 of the paragraphs. Provide (number of questions + 3) headings that summarise MAIN ideas, including 3 distractors. "answer" is the 1-based index of the correct heading in "headings". Each heading used at most once.""",
    "completion": """{"type": "completion", "questions": [{"sentence": "a sentence with ____ for the missing words", "answer": "word(s)", "evidence": "exact quote", "explain": "..."}]}
  4 sentences. Instruction: NO MORE THAN TWO WORDS from the passage. The answer must be 1-2 words copied EXACTLY from the passage and must appear inside "evidence". Paraphrase the rest of the sentence.""",
}


def _gen_groups(llm: LLM, p: dict, types: list[str]) -> list:
    specs = "\n\n".join(f"- {QUESTION_TYPES[t]}:\n  {_SPEC[t]}" for t in types)
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Academic Reading test writer. Return ONLY valid JSON."},
        {"role": "user", "content": f"""=== PASSAGE: {p['title']} ===
{_passage_for_prompt(p)}

Write IELTS Reading questions for this passage, one group per type below, in this order:
{specs}

Rules for EVERY question:
- "evidence": copy character-by-character ONE sentence (or part of a sentence, at least 8 words) from the passage that proves the answer. It must exist verbatim in the passage.
- "explain": in VIETNAMESE, 1-2 sentences explaining why this is the answer (and why tempting options are wrong).
- Questions in each group follow the order of the passage where possible, like the real test.

Return JSON: {{"groups": [ ...one object per type... ]}}"""},
    ], temperature=0.3, max_tokens=5000)
    return [g for g in data.get("groups") or [] if isinstance(g, dict)]


def _validate(groups: list, p: dict, types: list[str]) -> list:
    pn = _norm(passage_text(p))
    labels = {x["label"] for x in p["paragraphs"]}
    out = []
    for g in groups:
        t = g.get("type")
        if t not in types or any(o["type"] == t for o in out):
            continue
        qs = []
        headings = []
        if t == "headings":
            headings = [str(h).strip() for h in g.get("headings") or [] if str(h).strip()][:len(ROMAN)]
            if len(set(map(_norm, headings))) != len(headings):
                continue
        used_headings = set()
        for q in g.get("questions") or []:
            if not isinstance(q, dict):
                continue
            ev = str(q.get("evidence") or "").strip()
            base = {"evidence": ev, "explain": str(q.get("explain") or "").strip()}
            if t == "tfng":
                ans = str(q.get("answer") or "").upper().strip()
                if ans == "NOTGIVEN":
                    ans = "NOT GIVEN"
                if ans not in TFNG or not q.get("statement"):
                    continue
                if ans != "NOT GIVEN" and not _in_passage(ev, pn):
                    continue
                qs.append({**base, "statement": str(q["statement"]).strip(), "answer": ans})
            elif t == "mcq":
                opts = [str(o).strip() for o in q.get("options") or []]
                ans = str(q.get("answer") or "").strip().upper()[:1]
                if len(opts) != 4 or ans not in "ABCD" or not ans or not q.get("question") or not _in_passage(ev, pn):
                    continue
                opts = [re.sub(r"^[A-D][.)]\s+", "", o) for o in opts]
                qs.append({**base, "question": str(q["question"]).strip(), "options": opts, "answer": ans})
            elif t == "headings":
                para = str(q.get("paragraph") or "").strip().upper()[:1]
                try:
                    idx = int(q.get("answer")) - 1
                except (TypeError, ValueError):
                    continue
                if para not in labels or not (0 <= idx < len(headings)) or idx in used_headings:
                    continue
                if not _in_passage(ev, pn):
                    continue
                used_headings.add(idx)
                qs.append({**base, "paragraph": para, "answer": ROMAN[idx]})
            elif t == "completion":
                ans = re.sub(r"\s+", " ", str(q.get("answer") or "")).strip(" .,")
                sent = str(q.get("sentence") or "")
                if not ans or len(ans.split()) > 2 or "__" not in sent:
                    continue
                if not _in_passage(ev, pn) or _norm(ans) not in _norm(ev):
                    continue
                sent = re.sub(r"_{2,}", "______", sent)
                qs.append({**base, "sentence": sent.strip(), "answer": ans})
        if t == "headings":
            qs.sort(key=lambda q: q["paragraph"])
            if len(qs) < 3 or len(headings) < len(qs) + 2:
                continue
        elif len(qs) < 2:
            continue
        grp = {"type": t, "questions": qs}
        if t == "headings":
            grp["headings"] = headings
        out.append(grp)
    out.sort(key=lambda g: types.index(g["type"]))
    return out


def _verify(llm: LLM, p: dict, groups: list) -> list:
    """Cho AI làm bài như thí sinh (không thấy đáp án). Câu nào AI trả lời khác đáp án
    → câu hỏi mơ hồ hoặc đáp án sai → loại. Hay gặp nhất ở TRUE/FALSE/NOT GIVEN."""
    lines, key = [], {}
    for gi, g in enumerate(groups):
        if g["type"] == "completion":
            continue
        if g["type"] == "headings":
            lines.append("List of headings: " + "; ".join(f"{ROMAN[i]}. {h}" for i, h in enumerate(g["headings"])))
        for qi, q in enumerate(g["questions"]):
            k = f"{gi}-{qi}"
            key[k] = q["answer"]
            if g["type"] == "tfng":
                lines.append(f"{k} [TRUE/FALSE/NOT GIVEN] {q['statement']}")
            elif g["type"] == "mcq":
                opts = " ".join(f"{'ABCD'[i]}. {o}" for i, o in enumerate(q["options"]))
                lines.append(f"{k} [A/B/C/D] {q['question']} {opts}")
            else:
                lines.append(f"{k} [heading number i-{ROMAN[len(g['headings']) - 1]}] Paragraph {q['paragraph']}")
    if not key:
        return groups
    data = llm.json([
        {"role": "system", "content": "You are a careful IELTS candidate with band 9 reading. Return ONLY valid JSON."},
        {"role": "user", "content": f"""=== PASSAGE ===
{_passage_for_prompt(p)}

Answer each question strictly from the passage. For TRUE/FALSE/NOT GIVEN: FALSE only if the passage contradicts the statement; NOT GIVEN if the passage does not say.
{chr(10).join(lines)}

Return JSON: {{"answers": {{"<id>": "<answer>", ...}}}}"""},
    ], temperature=0.0, max_tokens=800)
    got = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    out = []
    for gi, g in enumerate(groups):
        if g["type"] == "completion":
            out.append(g)
            continue
        keep = []
        for qi, q in enumerate(g["questions"]):
            a = str(got.get(f"{gi}-{qi}") or "").strip()
            a = a.lower() if g["type"] == "headings" else a.upper()
            if a.replace("NOTGIVEN", "NOT GIVEN") == q["answer"]:
                keep.append(q)
        if len(keep) >= (3 if g["type"] == "headings" else 2):
            out.append({**g, "questions": keep})
    return out


INSTRUCTIONS = {
    "tfng": "Do the following statements agree with the information given in the passage? Choose TRUE if the statement agrees with the information, FALSE if the statement contradicts the information, or NOT GIVEN if there is no information on this.",
    "mcq": "Choose the correct letter, A, B, C or D.",
    "headings": "The passage has several paragraphs. Choose the correct heading for each paragraph from the list of headings below.",
    "completion": "Complete the sentences below. Choose NO MORE THAN TWO WORDS from the passage for each answer.",
}


def generate(llm: LLM, topic_hint: str = "", types: Optional[list] = None) -> dict:
    types = [t for t in (types or DEFAULT_TYPES) if t in QUESTION_TYPES] or DEFAULT_TYPES
    topic = (topic_hint or "").strip()[:120] or random.choice(TOPIC_POOL)
    p = _gen_passage(llm, topic)
    groups = []
    for _ in range(2):  # thử lại một lần nếu quá ít câu hỏi qua được kiểm tra
        got = _validate(_gen_groups(llm, p, types), p, types)
        got = _verify(llm, p, got)
        if sum(len(g["questions"]) for g in got) > sum(len(g["questions"]) for g in groups):
            groups = got
        if sum(len(g["questions"]) for g in groups) >= 10:
            break
    total = sum(len(g["questions"]) for g in groups)
    if total < 6:
        raise ValueError("AI ra câu hỏi chưa đạt yêu cầu, vui lòng tạo lại.")
    n = 1
    for g in groups:
        g["instructions"] = INSTRUCTIONS[g["type"]]
        for q in g["questions"]:
            q["n"] = n
            n += 1
    return {**p, "groups": groups, "questions": [q["n"] for g in groups for q in g["questions"]],
            "timeLimit": TIME_LIMIT_MIN, "model": llm.last_model}


def public_view(data: dict) -> dict:
    """Bản gửi cho học sinh khi chưa nộp bài: bỏ đáp án, trích dẫn, giải thích."""
    hidden = ("answer", "evidence", "explain")
    return {**data, "groups": [
        {**g, "questions": [{k: v for k, v in q.items() if k not in hidden} for q in g["questions"]]}
        for g in data.get("groups") or []
    ]}


# ─── 3. Chấm ─────────────────────────────────────────────────────────────────

def _strip_articles(s: str) -> str:
    return re.sub(r"^(a|an|the)\s+", "", s)


def band_for(score: int, total: int) -> float:
    if not total:
        return 0.0
    scaled = round(score / total * 40)
    for threshold, band in BAND_TABLE:
        if scaled >= threshold:
            return band
    return 2.0 if scaled > 0 else 0.0


def grade(data: dict, answers: dict) -> dict:
    items, score = [], 0
    for g in data.get("groups") or []:
        for q in g["questions"]:
            given = str(answers.get(str(q["n"])) or "").strip()
            if g["type"] == "completion":
                a, b = _norm(given), _norm(q["answer"])
                ok = bool(a) and (a == b or _strip_articles(a) == _strip_articles(b))
            elif g["type"] == "headings":
                ok = given.lower() == q["answer"]
            else:
                ok = given.upper() == q["answer"]
            score += ok
            items.append({"n": q["n"], "type": g["type"], "given": given, "correct": ok})
    total = len(items)
    by_type = {}
    for it in items:
        s = by_type.setdefault(it["type"], {"correct": 0, "total": 0})
        s["total"] += 1
        s["correct"] += it["correct"]
    return {"score": score, "total": total, "band": band_for(score, total), "items": items, "byType": by_type}
