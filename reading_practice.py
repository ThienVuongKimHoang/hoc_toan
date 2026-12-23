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

# Độ khó: hướng dẫn cho AI viết bài + ra câu hỏi, và ngưỡng chép nguyên văn cho phép
# (câu hỏi trùng ≥ maxCopy từ liên tiếp với bài → loại, vì thí sinh chỉ cần dò chữ).
LEVELS = {
    "medium": {
        "label": "Band 6–6.5 · như Passage 1",
        "words": "750-850", "maxCopy": 6,
        "passage": """- Style of Cambridge IELTS Passage 1: mainly factual and descriptive, clear organisation.
- Vocabulary at B2-C1: academic but mostly familiar words; sentences of moderate length.""",
        "questions": """- Paraphrase questions with synonyms; avoid copying long stretches of the passage.""",
    },
    "hard": {
        "label": "Band 7–7.5 · như Passage 2",
        "words": "850-950", "maxCopy": 5,
        "passage": """- Style of Cambridge IELTS Passage 2: an academic discussion that weighs evidence and competing explanations, not just a list of facts.
- Dense C1 vocabulary, including many lower-frequency words beyond the Academic Word List (e.g. "precipitate", "ostensibly", "hitherto", "corroborate", "untenable", "proliferate", "nuanced", "attenuate"), precise collocations and some idiomatic academic phrasing.
- Varied, often long sentences: nominalisation, participle clauses, inversion, concessive structures ("Although...", "Notwithstanding..."), hedging ("it would appear", "arguably").
- Opinions are often reported indirectly; the reader must work out who believes what. Do not label every paragraph with a researcher's name.""",
        "questions": """- Questions must test understanding, not word-matching: paraphrase every statement/question/option with DIFFERENT vocabulary and structure from the passage (synonyms, active↔passive, nominalisation).
- Do NOT use researcher names, dates or numbers as the only way to locate an answer; at most 1-2 questions in the whole test may mention a person's name.
- Multiple choice: include questions about the writer's purpose or opinion ("Why does the writer mention...?", "What point is made in paragraph C?"). Every distractor must use words that DO appear in the passage but state something the passage does not say.
- TRUE/FALSE/NOT GIVEN: NOT GIVEN statements must be closely related to the passage content (tempting), FALSE statements contradict a detail subtly (e.g. "all" vs "some", cause vs effect).
- Headings must summarise the main idea in abstract terms; distractor headings reuse key words from the wrong paragraphs.""",
    },
    "expert": {
        "label": "Band 8+ · như Passage 3",
        "words": "900-1050", "maxCopy": 4,
        "passage": """- Style of the hardest Cambridge IELTS Passage 3: abstract, argumentative and discursive (e.g. philosophy of science, theories in psychology, debates in economics or linguistics), with the writer's own stance emerging gradually and sometimes implicitly.
- Very dense C1-C2 vocabulary, many low-frequency words and academic idioms (e.g. "concomitant", "intractable", "obfuscate", "ostensibly", "contingent upon", "a moot point", "to fly in the face of", "by no means", "pervasive", "putative").
- Long, complex sentences with embedded clauses, nominalisation, inversion, ellipsis, hedging and concession; ideas developed across paragraphs, with counter-arguments that the writer then qualifies or rejects.
- Few names and numbers; the difficulty comes from ideas and language, not from scanning for details.""",
        "questions": """- Every question must require understanding of meaning, inference or the writer's view: paraphrase completely with different vocabulary and structure; never copy phrases from the passage.
- Do not mention people's names, dates or numbers in questions.
- Multiple choice: focus on the writer's purpose, attitude and main arguments; each distractor is a plausible misreading that reuses passage vocabulary.
- TRUE/FALSE/NOT GIVEN (or the writer's claims): include statements about what the writer believes; NOT GIVEN must be very tempting; FALSE contradicts the meaning, not a single word.
- Headings: abstract and paraphrased; distractors share key words with the wrong paragraphs.""",
    },
}
DEFAULT_LEVEL = "hard"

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

def _gen_passage(llm: LLM, topic: str, level: str) -> dict:
    lv = LEVELS[level]
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Academic Reading test writer. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write ONE IELTS Academic Reading passage about: {topic}.

Requirements:
- {lv['words']} words, 6-7 paragraphs, like a real Cambridge IELTS Academic passage (academic magazine / popular-science journal).
{lv['passage']}
- Rich in testable content: causes and effects, contrasting views, qualifications, the writer's evaluation.
- Each paragraph has one clear main idea (so it can be matched to a heading).
- Write naturally like a skilled human journalist-academic: do not cram rare words into every sentence, and keep the passage accurate and coherent.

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


def _proofread(llm: LLM, p: dict) -> dict:
    """AI viết bài dài hay lỡ một từ làm câu ngược nghĩa (vd. "rendered intact" thay cho
    "rendered untenable"). Cho AI soát lại như biên tập viên, chỉ sửa đúng cụm sai —
    làm TRƯỚC khi ra câu hỏi để "evidence" trích từ bản đã sửa."""
    try:
        data = llm.json([
            {"role": "system", "content": "You are a meticulous copy editor for an academic magazine. Return ONLY valid JSON."},
            {"role": "user", "content": f"""Proofread this passage. Find ONLY real errors: a word that makes the sentence say the opposite of what the context means, a sentence that contradicts the rest of the paragraph, nonsense or an ungrammatical phrase, a wrong word choice, or a factual claim that is clearly wrong. Do NOT rewrite for style, and do not simplify vocabulary that is used correctly.

{_passage_for_prompt(p)}

For each error give the SHORTEST exact span (copied character-by-character, 2-15 words) and its corrected replacement.
Return JSON: {{"fixes": [{{"paragraph": "D", "original": "exact span", "fixed": "corrected span", "reason": "..."}}]}}  (empty list if none)"""},
        ], temperature=0.0, max_tokens=1500)
    except Exception:
        return p
    paras = {x["label"]: x for x in p["paragraphs"]}
    for fx in (data.get("fixes") or [])[:8]:
        if not isinstance(fx, dict):
            continue
        para = paras.get(str(fx.get("paragraph") or "").strip().upper()[:1])
        orig, fixed = str(fx.get("original") or "").strip(), str(fx.get("fixed") or "").strip()
        if not para or not orig or not fixed or orig == fixed:
            continue
        # chỉ nhận sửa cục bộ: cụm gốc xuất hiện đúng 1 lần, độ dài không đổi quá nhiều
        if para["text"].count(orig) != 1 or not (2 <= len(orig.split()) <= 15) \
                or abs(len(fixed.split()) - len(orig.split())) > 5:
            continue
        para["text"] = para["text"].replace(orig, fixed)
    return p


# ─── 2. Câu hỏi ──────────────────────────────────────────────────────────────

def _passage_for_prompt(p: dict) -> str:
    return "\n\n".join(f"[{x['label']}] {x['text']}" for x in p["paragraphs"])


_SPEC = {
    "tfng": """{"type": "tfng", "questions": [{"statement": "...", "answer": "TRUE|FALSE|NOT GIVEN", "evidence": "exact quote", "explain": "..."}]}
  5 statements, mixing all three answers (at least 1 FALSE and 1 NOT GIVEN). TRUE = the passage states it; FALSE = the passage contradicts it; NOT GIVEN = the passage says nothing about it (for NOT GIVEN, "evidence" is the closest related sentence that shows the information is missing). Paraphrase — do not copy sentences from the passage.""",
    "mcq": """{"type": "mcq", "questions": [{"question": "...", "options": ["...", "...", "...", "..."], "answer": "A|B|C|D", "evidence": "exact quote", "explain": "..."}]}
  3 questions, 4 options each, exactly one correct; distractors must be plausible and mention things from the passage.""",
    "headings": """{"type": "headings", "headings": ["heading 1", "heading 2", ...], "questions": [{"paragraph": "B", "answer": 3, "evidence": "exact quote", "explain": "..."}]}
  Ask about 4 of the paragraphs. Provide exactly (number of questions + 3) headings: one correct heading per question, plus 3 DISTRACTORS. A distractor reuses key words or a minor detail from the passage but is NOT the main idea of ANY paragraph — including the paragraphs you do not ask about (never just list headings for the remaining paragraphs). "answer" is the 1-based index of the correct heading in "headings". Each heading used at most once.""",
    "completion": """{"type": "completion", "questions": [{"sentence": "a sentence with ____ for the missing words", "answer": "word(s)", "evidence": "exact quote", "explain": "..."}]}
  5 sentences. Instruction: NO MORE THAN TWO WORDS from the passage. The answer must be 1-2 words copied EXACTLY from the passage and must appear inside "evidence". Paraphrase the rest of the sentence. With the answer inserted, the sentence must be grammatical and true to the passage, and the answer must be the ONLY words from the passage that fit.""",
}


def _gen_groups(llm: LLM, p: dict, types: list[str], level: str) -> list:
    specs = "\n\n".join(f"- {QUESTION_TYPES[t]}:\n  {_SPEC[t]}" for t in types)
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Academic Reading test writer. Return ONLY valid JSON."},
        {"role": "user", "content": f"""=== PASSAGE: {p['title']} ===
{_passage_for_prompt(p)}

Write IELTS Reading questions for this passage, one group per type below, in this order:
{specs}

Difficulty: {LEVELS[level]['label']}. Make the questions as challenging as the real test at this level:
{LEVELS[level]['questions']}
- Never copy {LEVELS[level]['maxCopy']} or more consecutive words from the passage into a statement, question, option or completion sentence (except the completion answer itself).

Rules for EVERY question:
- "evidence": copy character-by-character ONE sentence (or part of a sentence, at least 8 words) from the passage that proves the answer. It must exist verbatim in the passage.
- "explain": in VIETNAMESE, 1-2 sentences explaining why this is the answer (and why tempting options are wrong).
- Questions in each group follow the order of the passage where possible, like the real test.

Return JSON: {{"groups": [ ...one object per type... ]}}"""},
    ], temperature=0.3, max_tokens=5000)
    return [g for g in data.get("groups") or [] if isinstance(g, dict)]


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (s or "").lower())


_STOP = set("a an the of in on at to for from by with and or but as is are was were be been that this these those "
             "it its their there which who whom than then into about over under between such not no".split())


def _copies(text: str, passage_ngrams: set, n: int) -> bool:
    """Câu hỏi có chép ≥ n từ liên tiếp của bài không (bỏ qua cụm toàn từ chức năng
    như "in the case of" — trùng mấy cụm đó là bình thường)."""
    w = _words(text)
    for i in range(len(w) - n + 1):
        g = tuple(w[i:i + n])
        if g in passage_ngrams and sum(x not in _STOP for x in g) >= 2:
            return True
    return False


def _validate(groups: list, p: dict, types: list[str], level: str = DEFAULT_LEVEL) -> list:
    pn = _norm(passage_text(p))
    n = LEVELS[level]["maxCopy"]
    pw = _words(passage_text(p))
    grams = {tuple(pw[i:i + n]) for i in range(len(pw) - n + 1)}
    copied = lambda t: _copies(t, grams, n)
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
                if copied(q["statement"]):
                    continue
                qs.append({**base, "statement": str(q["statement"]).strip(), "answer": ans})
            elif t == "mcq":
                opts = [str(o).strip() for o in q.get("options") or []]
                ans = str(q.get("answer") or "").strip().upper()[:1]
                if len(opts) != 4 or ans not in "ABCD" or not ans or not q.get("question") or not _in_passage(ev, pn):
                    continue
                opts = [re.sub(r"^[A-D][.)]\s+", "", o) for o in opts]
                if copied(q["question"]) or copied(opts["ABCD".index(ans)]):
                    continue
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
                if any(copied(part) for part in sent.split("______")):
                    continue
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
            elif g["type"] == "completion":
                lines.append(f"{k} [NO MORE THAN TWO WORDS from the passage] {q['sentence']}")
            else:
                lines.append(f"{k} [heading number i-{ROMAN[len(g['headings']) - 1]}] Paragraph {q['paragraph']}")
        if g["type"] == "headings":
            # Tiêu đề không dùng làm đáp án phải là bẫy thật, không được là ý chính của đoạn nào
            used = {q["answer"] for q in g["questions"]}
            for i, h in enumerate(g["headings"]):
                if ROMAN[i] not in used:
                    lines.append(f"{gi}-h{i} [paragraph letter, or NONE] Which paragraph's MAIN idea does heading "
                                 f"'{h}' accurately summarise? Answer NONE if it only matches a minor detail or "
                                 f"distorts the passage.")
    if not key:
        return groups
    data = llm.json([
        {"role": "system", "content": "You are a careful IELTS candidate with band 9 reading. Return ONLY valid JSON."},
        {"role": "user", "content": f"""=== PASSAGE ===
{_passage_for_prompt(p)}

Answer each question strictly from the passage. For completion, copy the missing word(s) exactly from the passage. For TRUE/FALSE/NOT GIVEN: FALSE only if the passage contradicts the statement; NOT GIVEN if the passage does not say.
{chr(10).join(lines)}

Return JSON: {{"answers": {{"<id>": "<answer>", ...}}}}"""},
    ], temperature=0.0, max_tokens=1500)
    got = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    out = []
    for gi, g in enumerate(groups):
        keep = []
        for qi, q in enumerate(g["questions"]):
            a = str(got.get(f"{gi}-{qi}") or "").strip()
            if g["type"] == "completion":
                if _completion_ok(a, q["answer"]):
                    keep.append(q)
                continue
            a = a.lower() if g["type"] == "headings" else a.upper()
            if a.replace("NOTGIVEN", "NOT GIVEN") == q["answer"]:
                keep.append(q)
        if g["type"] == "headings":
            g = _rebuild_headings(g, keep, gi, got)
            if not g:
                continue
            keep = g["questions"]
        if len(keep) >= (3 if g["type"] == "headings" else 2):
            out.append({**g, "questions": keep})
    return out


def _rebuild_headings(g: dict, keep: list, gi: int, got: dict) -> Optional[dict]:
    """Bỏ tiêu đề bẫy mà thí sinh giỏi thấy khớp ý chính của một đoạn (thường là tiêu đề
    đúng của đoạn không được hỏi), đánh số lại. Cần còn ≥ 2 bẫy thật, không thì bỏ nhóm."""
    used = {q["answer"] for q in keep}
    headings, remap, decoys = [], {}, 0
    for i, h in enumerate(g["headings"]):
        r = ROMAN[i]
        if r not in used:
            verdict = str(got.get(f"{gi}-h{i}") or "").strip().upper()
            if verdict != "NONE":
                continue
            decoys += 1
        remap[r] = ROMAN[len(headings)]
        headings.append(h)
    if decoys < 2:
        return None
    qs = [{**q, "answer": remap[q["answer"]]} for q in keep]
    return {**g, "headings": headings, "questions": qs}


INSTRUCTIONS = {
    "tfng": "Do the following statements agree with the information given in the passage? Choose TRUE if the statement agrees with the information, FALSE if the statement contradicts the information, or NOT GIVEN if there is no information on this.",
    "mcq": "Choose the correct letter, A, B, C or D.",
    "headings": "The passage has several paragraphs. Choose the correct heading for each paragraph from the list of headings below.",
    "completion": "Complete the sentences below. Choose NO MORE THAN TWO WORDS from the passage for each answer.",
}


def generate(llm: LLM, topic_hint: str = "", types: Optional[list] = None, level: str = DEFAULT_LEVEL) -> dict:
    types = [t for t in (types or DEFAULT_TYPES) if t in QUESTION_TYPES] or DEFAULT_TYPES
    level = level if level in LEVELS else DEFAULT_LEVEL
    topic = (topic_hint or "").strip()[:120] or random.choice(TOPIC_POOL)
    p = _proofread(llm, _gen_passage(llm, topic, level))
    groups = []
    for _ in range(2):  # thử lại một lần nếu quá ít câu hỏi qua được kiểm tra
        got = _validate(_gen_groups(llm, p, types, level), p, types, level)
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
            "timeLimit": TIME_LIMIT_MIN, "model": llm.last_model, "level": level}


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


def _completion_ok(given: str, answer: str) -> bool:
    a, b = _norm(given), _norm(answer)
    return bool(a) and (a == b or _strip_articles(a) == _strip_articles(b))


def grade(data: dict, answers: dict) -> dict:
    items, score = [], 0
    for g in data.get("groups") or []:
        for q in g["questions"]:
            given = str(answers.get(str(q["n"])) or "").strip()
            if g["type"] == "completion":
                ok = _completion_ok(given, q["answer"])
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
