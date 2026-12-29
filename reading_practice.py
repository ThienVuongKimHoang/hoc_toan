"""
Luyện Reading IELTS (Academic) — thử nghiệm riêng tư (cùng bộ tài khoản với Writing/Từ vựng).

  1. AI (Qwen trên GPU, xem writing_practice.LLM) viết 1 bài đọc học thuật ~800 từ,
     chia đoạn A, B, C… như đề thật.
  2. AI ra câu hỏi theo các dạng IELTS: TRUE/FALSE/NOT GIVEN, trắc nghiệm A–D,
     Matching headings… — đủ 14 dạng của đề thật, mỗi passage chọn ngẫu nhiên 2–3 dạng (13–14 câu)
     theo LAYOUTS; có chế độ đề đủ 3 passage / 40 câu / 60 phút (generate_test). MỖI câu phải kèm "evidence" — trích nguyên
     văn câu trong bài chứa đáp án. Code kiểm tra evidence có thật trong bài, đáp án
     điền từ có thật trong bài…; câu nào không qua bị loại (AI hay ra đáp án sai/bịa).
  3. Chấm bằng code (không gọi AI): so đáp án, quy đổi band ước tính theo thang 40 câu.
"""
from __future__ import annotations

import random
import re
from typing import Optional

import label_diagram as ld
from writing_practice import LLM

QUESTION_TYPES = {
    "tfng": "TRUE / FALSE / NOT GIVEN",
    "ynng": "YES / NO / NOT GIVEN",
    "mcq": "Multiple choice",
    "multi": "Multiple choice (choose TWO)",
    "headings": "Matching headings",
    "info": "Matching information",
    "features": "Matching features",
    "endings": "Matching sentence endings",
    "summary_box": "Summary completion (from a box)",
    "completion": "Sentence completion",
    "summary": "Summary completion",
    "notes": "Note completion",
    "table": "Table completion",
    "flow": "Flow-chart completion",
    "short": "Short-answer questions",
    "diagram": "Diagram label completion",
}
TFNG = ("TRUE", "FALSE", "NOT GIVEN")
YNNG = ("YES", "NO", "NOT GIVEN")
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

def _gen_passage(llm: LLM, topic: str, level: str, needs: str = "") -> dict:
    lv = LEVELS[level]
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Academic Reading test writer. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write ONE IELTS Academic Reading passage about: {topic}.

Requirements:
- {lv['words']} words, 6-7 paragraphs, like a real Cambridge IELTS Academic passage (academic magazine / popular-science journal).
{lv['passage']}
- Rich in testable content: causes and effects, contrasting views, qualifications, the writer's evaluation.
- Each paragraph has one clear main idea (so it can be matched to a heading).
{("- " + needs) if needs else ""}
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


LIMIT_TEXT = {1: "ONE WORD ONLY", 2: "NO MORE THAN TWO WORDS", 3: "NO MORE THAN THREE WORDS"}

_SPEC = {
    "tfng": """{{"type": "tfng", "questions": [{{"statement": "...", "answer": "TRUE|FALSE|NOT GIVEN", "evidence": "exact quote", "explain": "..."}}]}}
  {n} statements about FACTS in the passage, mixing all three answers (at least 1 FALSE and 1 NOT GIVEN). TRUE = the passage states it; FALSE = the passage contradicts it; NOT GIVEN = the passage says nothing about it (for NOT GIVEN, "evidence" is the closest related sentence that shows the information is missing).""",
    "ynng": """{{"type": "ynng", "questions": [{{"statement": "...", "answer": "YES|NO|NOT GIVEN", "evidence": "exact quote", "explain": "..."}}]}}
  {n} statements about the WRITER'S VIEWS AND CLAIMS (what the writer believes, argues or doubts), mixing all three answers (at least 1 NO and 1 NOT GIVEN). YES = agrees with the writer's claims; NO = contradicts them; NOT GIVEN = impossible to say what the writer thinks about this.""",
    "mcq": """{{"type": "mcq", "questions": [{{"question": "...", "options": ["...", "...", "...", "..."], "answer": "A|B|C|D", "evidence": "exact quote", "explain": "..."}}]}}
  {n} questions, 4 options each, exactly one correct; distractors must be plausible and mention things from the passage.""",
    "multi": """{{"type": "multi", "questions": [{{"question": "Which TWO ... ?", "options": ["...", "...", "...", "...", "..."], "answers": ["B", "D"], "evidence": "exact quote proving the answers", "explain": "..."}}]}}
  Choose TWO letters: {n} item(s), each with 5 options (A-E) and exactly TWO correct answers ("answers", two different letters). The 3 wrong options mention things from the passage but are not true / not the ones asked about. Each item is worth 2 marks.""",
    "headings": """{{"type": "headings", "headings": ["heading 1", "heading 2", ...], "questions": [{{"paragraph": "B", "answer": 3, "evidence": "exact quote", "explain": "..."}}]}}
  Ask about {n} of the paragraphs (one question per paragraph, each paragraph at most once). The "headings" list MUST be longer than the number of questions. Provide exactly ({n} + 3) headings: one correct heading per question, plus 3 DISTRACTORS. A distractor reuses key words or a minor detail from the passage but is NOT the main idea of ANY paragraph — including the paragraphs you do not ask about. "answer" is the 1-based index of the correct heading in "headings". Each heading used at most once.""",
    "info": """{{"type": "info", "questions": [{{"statement": "a reference to ... / an explanation of ... / an example of ...", "answer": "C", "evidence": "exact quote from paragraph C", "explain": "..."}}]}}
  Matching information: {n} short noun phrases ("a description of…", "a comparison between…", "the reason why…", "a prediction about…"), each describing ONE specific piece of information found inside one paragraph (a detail, NOT the paragraph's main idea). "answer" is the paragraph letter; "evidence" must come from that paragraph. Use at least 3 different paragraphs; a letter may be used twice. Questions are NOT in passage order.""",
    "features": """{{"type": "features", "optionsTitle": "List of Researchers", "options": ["Name or item 1", "Name or item 2", "..."], "questions": [{{"statement": "...", "answer": "B", "evidence": "exact quote", "explain": "..."}}]}}
  Matching features: "options" are 3-5 people (researchers, experts), theories, places or periods NAMED in the passage (use the exact names). {n} statements, each a paraphrased finding, view or feature that belongs to exactly ONE option; "answer" is the letter of that option (A = first option). Use every option at least once or leave one as a distractor; a letter may be used more than once. Statements are NOT in passage order.""",
    "endings": """{{"type": "endings", "endings": ["ending 1", "ending 2", ...], "questions": [{{"start": "the first half of a sentence", "answer": "C", "evidence": "exact quote", "explain": "..."}}]}}
  Matching sentence endings: {n} sentence beginnings in passage order, and ({n} + 3) endings. Each beginning has exactly ONE correct ending ("answer" = its letter, A = first ending); the 3 extra endings are plausible but wrong for every beginning; every ending fits grammatically after any beginning, so grammar gives no clue. Each ending used at most once.""",
    "summary_box": """{{"type": "summary_box", "title": "short title of the summary", "box": ["word or short phrase", ...], "questions": [{{"sentence": "one sentence of the summary with ONE gap ______", "answer": "E", "evidence": "exact quote", "explain": "..."}}]}}
  Summary completion with a box: the questions are {n} CONSECUTIVE sentences that together form one summary of a section of the passage, in passage order. "box" has ({n} + 4) single words or 2-word phrases (all the same part of speech where possible); the correct words are PARAPHRASES of the passage (synonyms, not copied), the other 4 are tempting distractors. "answer" is the letter of the correct box item (A = first). Each box item used at most once.""",
    "completion": """{{"type": "completion", "questions": [{{"sentence": "a sentence with ______ for the missing words", "answer": "word(s)", "evidence": "exact quote", "explain": "..."}}]}}
  Sentence completion: {n} separate sentences in passage order. Word limit: {limit} taken from the passage.""",
    "summary": """{{"type": "summary", "title": "short title of the summary", "questions": [{{"sentence": "one sentence of the summary with ONE gap ______", "answer": "word(s)", "evidence": "exact quote", "explain": "..."}}]}}
  Summary completion: the questions are {n} CONSECUTIVE sentences that together form one coherent summary of a section of the passage, in passage order. Word limit: {limit} taken from the passage.""",
    "notes": """{{"type": "notes", "title": "short title of the notes", "questions": [{{"heading": "Sub-heading", "sentence": "• short note with ONE gap ______", "answer": "word(s)", "evidence": "exact quote", "explain": "..."}}]}}
  Note completion: {n} short notes (fragments, not full sentences) grouped under 2-3 sub-headings ("heading" repeats for notes under the same sub-heading), in passage order. Word limit: {limit} taken from the passage.""",
    "table": """{{"type": "table", "title": "short title of the table", "columns": ["Specific heading 1", "Specific heading 2", "Specific heading 3"], "questions": [{{"cells": ["cell", "cell with ONE gap ______", "cell"], "answer": "word(s)", "evidence": "exact quote", "explain": "..."}}]}}
  Table completion: 3 columns with SPECIFIC headings (e.g. "Type | Main feature | Drawback"); {n} rows, each a DIFFERENT item, each row has exactly 3 short cells and exactly ONE gap "______" (gaps in different columns across rows), rows in passage order. The answer must not appear in the other cells of its row. Word limit: {limit} taken from the passage.""",
    "flow": """{{"type": "flow", "title": "short title of the process", "questions": [{{"sentence": "one stage of the process with ONE gap ______", "answer": "word(s)", "evidence": "exact quote", "explain": "..."}}]}}
  Flow-chart completion: {n} consecutive stages of a process or sequence described in the passage, in the order they happen. Each box is a short note. Word limit: {limit} taken from the passage.""",
    "diagram": """{{"type": "diagram", "title": "what the diagram shows", "parts": [{{"label": "...", "r": 0, "c": 1, "shape": "box"}}], "links": [[0, 1]], "questions": [{{"part": 2, "answer": "word(s)", "evidence": "exact quote", "explain": "..."}}]}}
  Diagram label completion: the passage describes a device, building or structure. """ + ld.PARTS_SPEC.replace("{", "{{").replace("}", "}}") + """
  Exactly {n} parts have a gap "______" in their label; each has one question ("part" = index of that part in "parts"), in the order the parts are described in the passage. The other parts are labelled normally. Word limit: {limit} taken from the passage.""",
    "short": """{{"type": "short", "questions": [{{"question": "What / Which / Where … ?", "answer": "word(s)", "evidence": "exact quote", "explain": "..."}}]}}
  Short-answer questions: {n} wh-questions about specific facts, in passage order. Word limit: NO MORE THAN THREE WORDS taken from the passage.""",
}
FILL_TYPES = ("completion", "summary", "notes", "table", "flow", "short", "diagram")
LETTER_TYPES = ("info", "features", "endings", "summary_box")
# Cần thêm gì trong bài đọc để ra được dạng câu hỏi đó
PASSAGE_NEEDS = {
    "features": "Name 4-5 researchers, experts or theories and attribute a distinct view or finding to each, spread over several paragraphs.",
    "ynng": "The writer states their own opinions, claims and doubts clearly in several places.",
    "flow": "One or two paragraphs describe a process or sequence of stages step by step.",
    "diagram": "One or two paragraphs describe the physical parts of a device, building or structure and how they are connected (top, bottom, inside, next to).",
    "multi": "Include lists of several reasons, benefits or features where only some are confirmed.",
    "table": "Describe 3-4 comparable items (types, methods, periods, places) with parallel details (features, uses, drawbacks).",
    "info": "Paragraphs contain specific details of different kinds: an example, a reason, a comparison, a prediction, a definition, a problem.",
    "notes": "Include many concrete facts: materials, purposes, places, uses, results.",
    "summary": "Include many concrete facts: materials, purposes, places, uses, results.",
    "short": "Include many concrete facts: names of things, places, materials, purposes.",
}
# Thêm vài câu dự phòng để còn đủ sau khi loại câu lỗi
EXTRA = {"tfng": 2, "ynng": 2, "mcq": 1, "multi": 1, "diagram": 1, "headings": 1, "info": 1, "features": 1, "endings": 1, "summary_box": 1,
         "completion": 2, "summary": 2, "notes": 2, "table": 1, "flow": 2, "short": 2}
MIN_KEEP = {"headings": 3, "multi": 1, "diagram": 3}

# Cấu trúc 1 passage như đề thật: 2–3 dạng, 13–14 câu. Passage 1 thiên về chi tiết, Passage 3 thiên về ý kiến tác giả.
LAYOUTS = {
    "medium": [[("tfng", 6), ("notes", 7)], [("tfng", 5), ("table", 8)], [("info", 4), ("summary", 5), ("tfng", 4)],
               [("flow", 6), ("tfng", 7)], [("tfng", 7), ("short", 6)], [("table", 6), ("tfng", 7)],
               [("notes", 6), ("tfng", 4), ("short", 3)], [("tfng", 5), ("completion", 4), ("short", 4)],
               [("tfng", 6), ("diagram", 4), ("short", 3)], [("diagram", 5), ("tfng", 8)]],
    "hard": [[("headings", 6), ("tfng", 4), ("summary", 3)], [("info", 5), ("features", 4), ("summary", 4)],
             [("headings", 5), ("mcq", 4), ("completion", 4)], [("info", 4), ("endings", 4), ("short", 5)],
             [("features", 5), ("tfng", 4), ("summary_box", 4)], [("headings", 6), ("completion", 4), ("mcq", 3)],
             [("info", 4), ("features", 5), ("table", 4)], [("headings", 5), ("tfng", 5), ("flow", 3)],
             [("headings", 5), ("multi", 4), ("summary", 4)], [("info", 5), ("diagram", 4), ("tfng", 4)],
             [("features", 5), ("multi", 4), ("completion", 4)]],
    "expert": [[("mcq", 5), ("ynng", 5), ("summary_box", 4)], [("ynng", 6), ("endings", 5), ("mcq", 3)],
               [("mcq", 4), ("features", 5), ("ynng", 5)], [("summary_box", 5), ("mcq", 4), ("ynng", 5)],
               [("mcq", 6), ("ynng", 4), ("endings", 4)], [("headings", 5), ("ynng", 5), ("summary_box", 4)],
               [("info", 4), ("mcq", 5), ("ynng", 5)], [("ynng", 6), ("multi", 4), ("summary_box", 4)],
               [("mcq", 4), ("multi", 4), ("ynng", 6)]],
}
FALLBACK = {"medium": ["short", "completion", "tfng"], "hard": ["tfng", "completion", "short"],
            "expert": ["ynng", "mcq", "summary"]}
TEST_LEVELS = ("medium", "hard", "expert")       # đề đủ: Passage 1, 2, 3 khó dần
TEST_TIME_MIN = 60


def choose_layout(level: str, types: Optional[list] = None) -> list:
    if types:                       # người dùng tự chọn dạng → chia đều ~13 câu
        types = types[:5]
        base, rem = divmod(13, len(types))
        return [(t, max(3, base + (i < rem))) for i, t in enumerate(types)]
    return [tuple(x) for x in random.choice(LAYOUTS.get(level) or LAYOUTS[DEFAULT_LEVEL])]


def _limit_words(t: str) -> int:
    if t == "short":
        return 3
    if t == "completion":
        return 2
    return random.choice((1, 1, 2))


def _gen_groups(llm: LLM, p: dict, layout: list, level: str, limits: dict) -> list:
    specs = "\n\n".join(
        f"- {QUESTION_TYPES[t]}:\n  " + _SPEC[t].format(n=(n // 2 if t == "multi" else n) + EXTRA.get(t, 0),
                                                       limit=LIMIT_TEXT[limits.get(t, 2)])
        for t, n in layout)
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Academic Reading test writer. Return ONLY valid JSON."},
        {"role": "user", "content": f"""=== PASSAGE: {p['title']} ===
{_passage_for_prompt(p)}

Write IELTS Reading questions for this passage, one group per type below, in this order:
{specs}

Difficulty: {LEVELS[level]['label']}. Make the questions as challenging as the real test at this level:
{LEVELS[level]['questions']}
- Paraphrase: never copy {LEVELS[level]['maxCopy']} or more consecutive words from the passage into a statement, question, option, ending or sentence (except the gap answer itself).
- Gap answers ("______" questions): the answer is copied EXACTLY from the passage, appears inside "evidence", respects the word limit, and is the ONLY words from the passage that fit. "ONE WORD ONLY" means a single word.

Rules for EVERY question:
- "evidence": copy character-by-character ONE sentence (or part of a sentence, at least 8 words) from the passage that proves the answer. It must exist verbatim in the passage.
- "explain": in VIETNAMESE, 1-2 sentences explaining why this is the answer (and why tempting options are wrong).
- Different groups should test different parts of the passage where possible.

Return JSON: {{"groups": [ ...one object per type... ]}}"""},
    ], temperature=0.3, max_tokens=6000)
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


def _letter(v, n: int) -> Optional[str]:
    """Đáp án dạng chữ cái (A…) hoặc số thứ tự (1…) → chữ cái, None nếu ngoài khoảng."""
    s = str(v or "").strip().upper()
    if s[:1].isalpha() and (len(s) == 1 or not s[1].isalpha()):
        i = ord(s[0]) - 65
    else:
        try:
            i = int(s) - 1
        except ValueError:
            return None
    return chr(65 + i) if 0 <= i < n else None


def _clean_list(xs, limit: int = 12) -> list:
    out = [re.sub(r"^[A-L][.)]\s+", "", re.sub(r"\s+", " ", str(x)).strip()) for x in xs or []]
    out = [x for x in out if x][:limit]
    return out if len(set(map(_norm, out))) == len(out) else []


def _validate_group(g: dict, t: str, p: dict, level: str, limits: dict) -> Optional[dict]:
    pn = _norm(passage_text(p))
    n = LEVELS[level]["maxCopy"]
    pw = _words(passage_text(p))
    grams = {tuple(pw[i:i + n]) for i in range(len(pw) - n + 1)}
    copied = lambda x: _copies(x, grams, n)
    paras = {x["label"]: _norm(x["text"]) for x in p["paragraphs"]}
    out = {"type": t}
    opts = []
    if t == "headings":
        opts = _clean_list(g.get("headings"))
        if not opts:
            return None
        out["headings"] = opts
    elif t == "features":
        opts = _clean_list(g.get("options"), 6)
        if len(opts) < 3:
            return None
        out["options"] = opts
        out["optionsTitle"] = str(g.get("optionsTitle") or "List of options").strip()[:60]
    elif t == "endings":
        opts = _clean_list(g.get("endings"))
        if len(opts) < 4:
            return None
        out["endings"] = opts
    elif t == "summary_box":
        opts = _clean_list(g.get("box"))
        if len(opts) < 5:
            return None
        out["box"] = opts
    elif t == "table":
        cols = [str(c).strip() for c in g.get("columns") or [] if str(c).strip()]
        if not (2 <= len(cols) <= 4):
            return None
        out["columns"] = cols
    elif t == "diagram":
        parts, links, nr, nc = ld.clean(g.get("parts"), g.get("links"))
        if len(parts) < 4:
            return None
        raw_list = [x for x in g.get("parts") or [] if isinstance(x, dict)]
        pid = {id(x["src"]): i for i, x in enumerate(parts)}
        raw2new = {k: pid[id(x)] for k, x in enumerate(raw_list) if id(x) in pid}
        for x in parts:
            x.pop("src", None)
        out.update({"parts": parts, "links": links, "rows": nr, "cols": nc})
    if t in ("summary", "summary_box", "notes", "table", "flow", "diagram"):
        out["title"] = str(g.get("title") or "").strip()[:100]
    lw = limits.get(t, 2)
    if t in FILL_TYPES:
        out["limit"] = lw
    used, seen_ans, qs = set(), set(), []
    for q in g.get("questions") or []:
        if not isinstance(q, dict):
            continue
        ev = str(q.get("evidence") or "").strip()
        base = {"evidence": ev, "explain": str(q.get("explain") or "").strip()}
        ev_ok = _in_passage(ev, pn)
        if t in ("tfng", "ynng"):
            choices = TFNG if t == "tfng" else YNNG
            ans = str(q.get("answer") or "").upper().strip().replace("NOTGIVEN", "NOT GIVEN")
            st = str(q.get("statement") or "").strip()
            if ans not in choices or not st or (ans != "NOT GIVEN" and not ev_ok) or copied(st):
                continue
            qs.append({**base, "statement": st, "answer": ans})
        elif t == "multi":
            o = [re.sub(r"^[A-E][.)]\s+", "", str(x).strip()) for x in q.get("options") or []]
            ans = sorted({str(a).strip().upper()[:1] for a in q.get("answers") or []} & set("ABCDE"))
            qq = str(q.get("question") or "").strip()
            if len(o) != 5 or len(set(map(_norm, o))) != 5 or len(ans) != 2 or not qq or not ev_ok or copied(qq):
                continue
            if any(copied(o["ABCDE".index(a)]) for a in ans):
                continue
            qs.append({**base, "question": qq, "options": o, "answers": ans, "answer": ", ".join(ans)})
        elif t == "mcq":
            o = [re.sub(r"^[A-D][.)]\s+", "", str(x).strip()) for x in q.get("options") or []]
            ans = str(q.get("answer") or "").strip().upper()[:1]
            if len(o) != 4 or not ans or ans not in "ABCD" or not q.get("question") or not ev_ok:
                continue
            if copied(q["question"]) or copied(o["ABCD".index(ans)]):
                continue
            qs.append({**base, "question": str(q["question"]).strip(), "options": o, "answer": ans})
        elif t == "headings":
            para = str(q.get("paragraph") or "").strip().upper()[:1]
            try:
                idx = int(q.get("answer")) - 1
            except (TypeError, ValueError):
                continue
            if para not in paras or not (0 <= idx < len(opts)) or idx in used or not ev_ok:
                continue
            used.add(idx)
            qs.append({**base, "paragraph": para, "answer": ROMAN[idx]})
        elif t == "info":
            ans = str(q.get("answer") or "").strip().upper()[:1]
            st = str(q.get("statement") or "").strip()
            if ans not in paras or not st or not ev_ok or _norm(ev) not in paras[ans] or copied(st):
                continue
            qs.append({**base, "statement": st, "answer": ans})
        elif t in ("features", "endings", "summary_box"):
            ans = _letter(q.get("answer"), len(opts))
            key = "start" if t == "endings" else ("sentence" if t == "summary_box" else "statement")
            txt = re.sub(r"_{2,}", "______", str(q.get(key) or "").strip())
            if not ans or not txt or not ev_ok or copied(txt.replace("______", " ")):
                continue
            if t == "summary_box" and txt.count("______") != 1:
                continue
            if t != "features":                      # mỗi đuôi câu / mỗi từ trong hộp chỉ dùng 1 lần
                if ans in used:
                    continue
                used.add(ans)
            qs.append({**base, key: txt, "answer": ans})
        else:                                        # các dạng điền từ lấy từ bài
            ans = re.sub(r"\s+", " ", str(q.get("answer") or "")).strip(" .,;:")
            if not ans or len(ans.split()) > lw or not ev_ok or _norm(ans) not in _norm(ev) \
                    or _norm(ans) not in pn or _norm(ans) in seen_ans:
                continue
            item = {**base, "answer": ans}
            if t == "short":
                qq = str(q.get("question") or "").strip()
                if not qq or copied(qq):
                    continue
                item["question"] = qq
            elif t == "diagram":
                try:
                    k = raw2new[int(q.get("part"))]
                except (TypeError, ValueError, KeyError):
                    continue
                lab = out["parts"][k]["label"]
                if lab.count(ld.GAP) != 1 or k in used or _norm(ans) in _norm(lab.replace(ld.GAP, " ")):
                    continue
                used.add(k)
                out["parts"][k]["_answer"] = ans
                item["part"] = k
            elif t == "table":
                cells = [re.sub(r"_{2,}", "______", str(c).strip()) for c in q.get("cells") or []]
                if len(cells) != len(out["columns"]) or sum("______" in c for c in cells) != 1 \
                        or sum(c.count("______") for c in cells) != 1:
                    continue
                if any(_norm(ans) in _norm(c) for c in cells if "______" not in c):
                    continue
                item["cells"] = cells
            else:
                sent = re.sub(r"_{2,}", "______", str(q.get("sentence") or "").strip())
                if sent.count("______") != 1 or _norm(ans) in _norm(sent.replace("______", " ")):
                    continue
                if any(copied(part) for part in sent.split("______")):
                    continue
                item["sentence"] = sent
                if t == "notes":
                    item["heading"] = str(q.get("heading") or "").strip()[:80]
            seen_ans.add(_norm(ans))
            qs.append(item)
    if t == "diagram":            # ô trống không có câu hỏi hợp lệ → bỏ chỗ trống (nhãn còn lại phần chữ)
        for x in out["parts"]:
            if ld.GAP in x["label"] and "_answer" not in x:
                x["label"] = x["label"].replace(ld.GAP, "").strip(" -,:")
    if t == "headings":
        qs.sort(key=lambda q: q["paragraph"])
        # AI hay đưa thiếu tiêu đề bẫy → bớt câu (giữ ≥ 2 tiêu đề thừa) thay vì bỏ cả nhóm
        while len(qs) > 3 and len(opts) < len(qs) + 2:
            qs.pop(len(qs) // 2)
        if len(qs) < 3 or len(opts) < len(qs) + 2:
            return None
    elif len(qs) < 2:
        return None
    out["questions"] = qs
    return out


def _validate(groups: list, p: dict, layout: list, level: str, limits: dict) -> dict:
    """→ {type: nhóm hợp lệ}. Mỗi dạng chỉ lấy nhóm đầu tiên AI trả về."""
    want = {t for t, _ in layout}
    out = {}
    for g in groups:
        t = g.get("type")
        if t in want and t not in out:
            v = _validate_group(g, t, p, level, limits)
            if v:
                out[t] = v
    return out


def _marks(g: Optional[dict]) -> int:
    if not g:
        return 0
    return 2 * len(g["questions"]) if g["type"] == "multi" else len(g["questions"])


def _fix_diagram(g: dict) -> dict:
    """Sau khi bỏ câu (kiểm tra / cắt bớt): nhãn của câu bị bỏ điền sẵn đáp án; xoá đáp án ẩn khỏi sơ đồ."""
    if g["type"] != "diagram":
        return g
    kept = {q["part"] for q in g["questions"]}
    parts = []
    for i, x in enumerate(g["parts"]):
        x = dict(x)
        ans = x.pop("_answer", "")
        if ld.GAP in x["label"] and i not in kept:
            x["label"] = x["label"].replace(ld.GAP, ans).strip()
        parts.append(x)
    return {**g, "parts": parts}


def _opt_list(g: dict) -> list:
    return g.get("headings") or g.get("options") or g.get("endings") or g.get("box") or []


def _q_line(g: dict, q: dict) -> str:
    t = g["type"]
    if t == "tfng":
        return f"[TRUE/FALSE/NOT GIVEN] {q['statement']}"
    if t == "ynng":
        return f"[YES/NO/NOT GIVEN — does it agree with the WRITER'S claims?] {q['statement']}"
    if t == "mcq":
        return f"[A/B/C/D] {q['question']} " + " ".join(f"{'ABCD'[i]}. {o}" for i, o in enumerate(q["options"]))
    if t == "multi":
        return f"[TWO letters, e.g. \"B,D\"] {q['question']} " + " ".join(f"{'ABCDE'[i]}. {o}" for i, o in enumerate(q["options"]))
    if t == "headings":
        return f"[heading number i-{ROMAN[len(g['headings']) - 1]}] Paragraph {q['paragraph']}"
    if t == "info":
        return f"[paragraph letter] Which paragraph contains {q['statement']}?"
    if t == "features":
        return f"[letter of the option] {q['statement']}"
    if t == "endings":
        return f"[letter of the ending] {q['start']} …"
    if t == "summary_box":
        return f"[letter of the box word] {q['sentence']}"
    lim = f"[{LIMIT_TEXT[g.get('limit', 2)]} from the passage]"
    if t == "short":
        return f"{lim} {q['question']}"
    if t == "diagram":
        return f"{lim} {g.get('title') or 'Diagram'} — part {q['part']}: {g['parts'][q['part']]['label']}"
    if t == "table":
        return f"{lim} {g['title']} — " + " | ".join(f"{c}: {v}" for c, v in zip(g["columns"], q["cells"]))
    return f"{lim} {g.get('title') or ''} {q.get('heading') or ''} {q['sentence']}".strip()


def _verify(llm: LLM, p: dict, groups: list) -> list:
    """Cho AI làm bài như thí sinh (không thấy đáp án). Câu nào AI trả lời khác đáp án
    → câu hỏi mơ hồ hoặc đáp án sai → loại. Hay gặp nhất ở TRUE/FALSE/NOT GIVEN."""
    lines, key = [], {}
    for gi, g in enumerate(groups):
        t = g["type"]
        if t == "headings":
            lines.append("List of headings: " + "; ".join(f"{ROMAN[i]}. {h}" for i, h in enumerate(g["headings"])))
        elif t == "diagram":
            lines.append(ld.to_text(g.get("title") or "Diagram", g["parts"], g["links"]))
        elif t in ("features", "endings", "summary_box"):
            name = {"features": g.get("optionsTitle") or "Options", "endings": "Sentence endings",
                    "summary_box": "Box of words"}[t]
            lines.append(f"{name} for questions {gi}-*: " + "; ".join(f"{chr(65 + i)}. {o}" for i, o in enumerate(_opt_list(g))))
        for qi, q in enumerate(g["questions"]):
            k = f"{gi}-{qi}"
            key[k] = q["answer"]
            lines.append(f"{k} {_q_line(g, q)}")
        if t == "headings":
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

Answer each question strictly from the passage. For gap questions, copy the missing word(s) exactly from the passage. For TRUE/FALSE/NOT GIVEN: FALSE only if the passage contradicts the statement; NOT GIVEN if the passage does not say. For letter questions answer with the letter only.
{chr(10).join(lines)}

Return JSON: {{"answers": {{"<id>": "<answer>", ...}}}}"""},
    ], temperature=0.0, max_tokens=2000)
    got = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    out = []
    for gi, g in enumerate(groups):
        keep = []
        for qi, q in enumerate(g["questions"]):
            a = str(got.get(f"{gi}-{qi}") or "").strip()
            if g["type"] in FILL_TYPES:
                ok = _completion_ok(a, q["answer"])
            elif g["type"] == "multi":
                ok = sorted(set(re.findall(r"[A-E]", a.upper()))) == q["answers"]
            elif g["type"] == "headings":
                ok = a.lower() == q["answer"]
            else:
                ok = a.upper().replace("NOTGIVEN", "NOT GIVEN").rstrip(".") == q["answer"]
            if ok:
                keep.append(q)
        if g["type"] == "headings":
            g = _rebuild_headings(g, keep, gi, got)
            if not g:
                continue
            keep = g["questions"]
        if len(keep) >= MIN_KEEP.get(g["type"], 2):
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


IN_ORDER = {"tfng", "ynng", "mcq", "multi", "endings", "summary_box"} | set(FILL_TYPES)


def _trim(g: dict, n: int, p: dict) -> dict:
    """Bỏ câu dư (giữ trải đều bài đọc), xếp theo thứ tự bài như đề thật."""
    pn = _norm(passage_text(p))
    qs = g["questions"]
    if g["type"] == "multi":
        n = max(1, n // 2)
    if g["type"] in IN_ORDER:
        qs = sorted(qs, key=lambda q: pn.find(_norm(q["evidence"])) if q.get("evidence") else 0)
    if len(qs) > n:
        idx = sorted({round(i * (len(qs) - 1) / (n - 1)) for i in range(n)}) if n > 1 else [0]
        qs = [qs[i] for i in idx]
    return {**g, "questions": qs}


def _instructions(g: dict, p: dict) -> str:
    t = g["type"]
    L = lambda k: chr(64 + k)
    if t in FILL_TYPES:
        lim = LIMIT_TEXT[g.get("limit", 2)]
        what = {"completion": "Complete the sentences below.", "summary": "Complete the summary below.",
                "notes": "Complete the notes below.", "table": "Complete the table below.",
                "flow": "Complete the flow-chart below.", "short": "Answer the questions below.",
                "diagram": "Label the diagram below."}[t]
        return f"{what} Choose {lim} from the passage for each answer."
    if t == "multi":
        return "Choose TWO letters, A–E."
    if t == "info":
        n = len(p["paragraphs"])
        return (f"The passage has {n} paragraphs, A–{L(n)}. Which paragraph contains the following information? "
                f"NB You may use any letter more than once.")
    if t == "features":
        noun = re.sub(r"^list of\s+", "", g.get("optionsTitle") or "options", flags=re.I).lower()
        return (f"Look at the following statements and the list of {noun} below. Match each statement with the "
                f"correct option, A–{L(len(g['options']))}. NB You may use any letter more than once.")
    if t == "endings":
        return f"Complete each sentence with the correct ending, A–{L(len(g['endings']))}, below."
    if t == "summary_box":
        return f"Complete the summary using the list of words, A–{L(len(g['box']))}, below."
    return INSTRUCTIONS[t]


INSTRUCTIONS = {
    "tfng": "Do the following statements agree with the information given in the passage? Choose TRUE if the statement agrees with the information, FALSE if the statement contradicts the information, or NOT GIVEN if there is no information on this.",
    "ynng": "Do the following statements agree with the claims of the writer in the passage? Choose YES if the statement agrees with the claims of the writer, NO if the statement contradicts the claims of the writer, or NOT GIVEN if it is impossible to say what the writer thinks about this.",
    "mcq": "Choose the correct letter, A, B, C or D.",
    "headings": "The passage has several paragraphs. Choose the correct heading for each paragraph from the list of headings below.",
}


def build_passage(llm: LLM, topic: str, level: str, types: Optional[list] = None) -> dict:
    """1 passage hoàn chỉnh (chưa đánh số câu): bài đọc + các nhóm câu theo cấu trúc chọn."""
    layout = choose_layout(level, types)
    needs = " ".join(dict.fromkeys(PASSAGE_NEEDS[t] for t, _ in layout if t in PASSAGE_NEEDS))
    p = _proofread(llm, _gen_passage(llm, topic, level, needs))
    limits = {t: _limit_words(t) for t, _ in layout}
    best: dict = {}
    for attempt in range(3):          # sinh lại riêng những dạng còn thiếu câu
        need = [(t, n) for t, n in layout if _marks(best.get(t)) < n]
        if not need:
            break
        got = _validate(_gen_groups(llm, p, need, level, limits), p, need, level, limits)
        for g in _verify(llm, p, list(got.values())):
            if _marks(g) > _marks(best.get(g["type"])):
                best[g["type"]] = g
    # Dạng nào hỏng hẳn (hay gặp ở Matching headings: bẫy không đạt) → bù bằng dạng khác cho đủ câu
    deficit = sum(n for t, n in layout) - sum(min(n, _marks(best[t])) for t, n in layout if t in best)
    if deficit >= 3:
        sub = next((t for t in FALLBACK[level] if t not in dict(layout)), None)
        if sub:
            limits.setdefault(sub, _limit_words(sub))
            got = _validate(_gen_groups(llm, p, [(sub, deficit)], level, limits), p, [(sub, deficit)], level, limits)
            for g in _verify(llm, p, list(got.values())):
                best[sub] = g
                missing = next((i for i, (t, _) in enumerate(layout) if t not in best), None)
                if missing is not None:
                    layout[missing] = (sub, deficit)
                else:
                    layout.append((sub, deficit))
    groups = [_fix_diagram(_trim(best[t], n, p)) for t, n in layout if t in best]
    if sum(_marks(g) for g in groups) < 6:
        raise ValueError("AI ra câu hỏi chưa đạt yêu cầu, vui lòng tạo lại.")
    for g in groups:
        g["instructions"] = _instructions(g, p)
    return {**p, "groups": groups, "layout": [list(x) for x in layout], "level": level}


def _number(passages: list) -> list:
    n = 1
    for p in passages:
        for g in p["groups"]:
            for q in g["questions"]:
                q["n"] = n
                n += 1
                if g["type"] == "multi":     # chọn 2 đáp án = 2 câu (2 điểm), vd. Questions 14–15
                    q["n2"] = n
                    n += 1
    return [m for p in passages for g in p["groups"] for q in g["questions"] for m in (q["n"], q.get("n2")) if m]


def generate(llm: LLM, topic_hint: str = "", types: Optional[list] = None, level: str = DEFAULT_LEVEL) -> dict:
    types = [t for t in (types or []) if t in QUESTION_TYPES]
    level = level if level in LEVELS else DEFAULT_LEVEL
    topic = (topic_hint or "").strip()[:120] or random.choice(TOPIC_POOL)
    p = build_passage(llm, topic, level, types or None)
    qn = _number([p])
    return {**p, "mode": "passage", "questions": qn, "timeLimit": TIME_LIMIT_MIN, "model": llm.last_model}


def generate_test(llm_factory, topic_hint: str = "", progress=None) -> dict:
    """Đề đủ: 3 passage khó dần (song song), 40 câu, 60 phút."""
    from concurrent.futures import ThreadPoolExecutor
    topics = random.sample(TOPIC_POOL, 3)
    if (topic_hint or "").strip():
        topics[0] = topic_hint.strip()[:120]
    done = [0]

    def one(i):
        last = None
        for _ in range(2):
            try:
                llm = llm_factory()
                p = build_passage(llm, topics[i], TEST_LEVELS[i])
                p["model"] = llm.last_model
                break
            except Exception as e:
                last = e
        else:
            raise last
        done[0] += 1
        if progress:
            progress(20 + done[0] * 26, f"Xong {done[0]}/3 bài đọc…")
        return p

    if progress:
        progress(5, "AI đang viết 3 bài đọc (Passage 1–3)…")
    with ThreadPoolExecutor(3) as ex:
        passages = list(ex.map(one, range(3)))
    qn = _number(passages)
    return {"mode": "test", "title": "IELTS Academic Reading — Full test",
            "topic": " · ".join(p["topic"] for p in passages), "passages": passages, "questions": qn,
            "timeLimit": TEST_TIME_MIN, "level": "test", "model": passages[0].get("model")}


def all_groups(data: dict) -> list:
    return [g for p in (data.get("passages") or [data]) for g in p.get("groups") or []]


def public_view(data: dict) -> dict:
    """Bản gửi cho học sinh khi chưa nộp bài: bỏ đáp án, trích dẫn, giải thích."""
    hidden = ("answer", "answers", "evidence", "explain")

    def strip(p):
        return {**p, "groups": [
            {**g, "questions": [{k: v for k, v in q.items() if k not in hidden} for q in g["questions"]]}
            for g in p.get("groups") or []]}
    if data.get("passages"):
        return {**data, "passages": [strip(p) for p in data["passages"]]}
    return strip(data)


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
    for g in all_groups(data):
        for q in g["questions"]:
            if g["type"] == "multi":     # 2 ô, đúng thứ tự nào cũng được, mỗi đáp án đúng 1 điểm
                got = [str(answers.get(str(m)) or "").strip().upper()[:1] for m in (q["n"], q["n2"])]
                hits = len({x for x in got if x} & set(q["answers"]))
                for i, m in enumerate((q["n"], q["n2"])):
                    ok = hits > i
                    score += ok
                    items.append({"n": m, "type": "multi", "given": got[i], "correct": ok})
                continue
            given = str(answers.get(str(q["n"])) or "").strip()
            if g["type"] in FILL_TYPES:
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
