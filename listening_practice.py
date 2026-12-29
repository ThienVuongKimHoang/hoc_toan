"""
Luyện IELTS Listening — AI ra đề theo đúng khuôn 4 Part (mỗi Part 10 câu, 40 câu, nghe 1 lần).

Pipeline cho mỗi Part (4 Part chạy song song):
  1. Kịch bản: model trên GPU viết hội thoại/độc thoại đúng ngữ cảnh Part, CÓ BẪY như đề thật
     (người nói tự sửa, nhắc 2–3 phương án rồi bác bỏ, đánh vần tên, số dễ nhầm).
     Part 2 kèm sơ đồ dạng lưới để làm dạng điền nhãn bản đồ.
  2. Câu hỏi: viết riêng từ kịch bản. Mỗi câu kèm "line" (dòng chứa đáp án) + "evidence"
     (trích nguyên văn) — code kiểm tra trích dẫn có thật, đáp án điền từ đúng giới hạn từ
     và thật sự được nói ra, câu trắc nghiệm không chép nguyên cụm từ kịch bản.
  3. Kiểm tra chéo: cho AI làm bài như thí sinh (đọc kịch bản, không thấy đáp án) — câu nào
     AI trả lời khác đáp án → mơ hồ hoặc sai → loại.
  4. Giọng đọc: edge-tts (giọng Anh / Úc / Mỹ / Ireland… mỗi người nói một giọng); lỗi thì
     dùng Groq Orpheus. Ghép bằng miniaudio (giải mã) + lameenc (nén mp3) — không cần
     ffmpeg trong image — và ghi lại mốc thời gian từng dòng để sau khi nộp bấm vào lời
     thoại nghe lại đúng chỗ chứa đáp án.

Chấm bằng code: điền từ phải đúng chính tả và đúng giới hạn từ như thi thật; dạng chọn 2
đáp án tính 2 câu; quy đổi band theo thang 40 câu của IELTS Listening.
"""
from __future__ import annotations

import array
import asyncio
import os
import random
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

import logging

import httpx

import label_diagram as ld
from writing_practice import LLM

log = logging.getLogger("listening")

AUDIO_DIR = Path(__file__).parent / "listening_audio"
SAMPLE_RATE = 24000
READING_TIME_SEC = 30          # thời gian đọc câu hỏi trước mỗi Part (giao diện đếm ngược)

LETTERS = "ABCDEFGHIJ"

# ─── Khuôn 4 Part ────────────────────────────────────────────────────────────

PARTS = {
    1: {
        "label": "Part 1",
        "desc": "Hội thoại đời thường giữa 2 người — điền form/ghi chú",
        "setting": "a conversation between TWO people in an everyday social context. One person (a customer/caller) "
                   "asks for or gives information; the other (staff/agent) records details.",
        "speakers": "exactly 2 speakers",
        "words": "600-750",
        "rate": "+0%",
        "groups": [("notes", 10)],
        "limit": "ONE WORD AND/OR A NUMBER",
        "contexts": [
            "booking a holiday cottage", "joining a sports centre", "renting a flat", "reporting lost property",
            "enrolling in an evening course", "hiring a car", "booking a restaurant for a party",
            "registering a child for a summer camp", "arranging a house removal", "ordering a custom cake",
            "applying for a part-time job at a café", "booking a guided cycling tour", "joining a library",
            "arranging a home internet installation", "booking a wedding venue", "volunteering at a festival",
        ],
        "traps": "names spelled out letter by letter, a phone number or postcode, a price, a date or time; "
                 "the caller changes their mind or corrects a detail at least twice; the agent offers two options "
                 "and one is rejected.",
    },
    2: {
        "label": "Part 2",
        "desc": "Độc thoại đời thường — sơ đồ/bản đồ + trắc nghiệm",
        "setting": "a MONOLOGUE in an everyday social context: one speaker (guide, manager, radio presenter, "
                   "volunteer co-ordinator) gives information to a group of visitors or listeners.",
        "speakers": "exactly 1 speaker (a short opening sentence from a second person, e.g. a host introducing the speaker, is allowed)",
        "words": "650-800",
        "rate": "+0%",
        "groups": [("map", 5), ("mcq", 5)],
        "limit": "ONE WORD AND/OR A NUMBER",
        "contexts": [
            "a guide welcoming visitors to a country park", "a talk to new staff at a hotel",
            "a radio report on a town's new sports complex", "an introduction to a museum's new wing",
            "a tour of a university campus for new students", "a talk about a community garden project",
            "an orientation at an outdoor activity centre", "a presentation about a renovated shopping centre",
            "a guide at a heritage farm", "a talk to volunteers at a wildlife sanctuary",
            "a manager showing new members around a leisure centre", "a talk about a city's new library",
        ],
        "traps": "the speaker mentions a place, then says it has moved or is closed; describes two locations "
                 "close together; for multiple choice, all three options are mentioned but two are ruled out "
                 "(not yet, no longer, only for staff, it was planned but cancelled).",
    },
    3: {
        "label": "Part 3",
        "desc": "Thảo luận học thuật 2–3 người — trắc nghiệm, chọn 2 đáp án, ghép nối",
        "setting": "a DISCUSSION in an educational or training context: two students, or two students and a tutor, "
                   "discuss an assignment, research project, presentation or course.",
        "speakers": "2 or 3 speakers",
        "words": "700-850",
        "rate": "+5%",
        "groups": [("mcq", 4), ("multi", 2), ("matching", 4)],
        "limit": "ONE WORD ONLY",
        "contexts": [
            "two students planning a presentation on urban bees", "a student and tutor reviewing a dissertation plan",
            "two students discussing a survey on food waste", "students evaluating a field trip to a wetland",
            "a tutor and two students discussing a marketing case study", "students comparing sources for an essay on sleep",
            "two engineering students discussing a bridge design project", "students planning research on museum visitors",
            "a student and tutor discussing a work placement report", "students reviewing an experiment on plant growth",
            "two students discussing a seminar on children's language learning", "students planning a documentary assignment",
        ],
        "traps": "speakers disagree and then one changes their mind; an idea is suggested then rejected; "
                 "opinions are attributed carefully (who thinks what); attitudes are expressed indirectly "
                 "(\"I wouldn't say it was a waste of time, but...\").",
    },
    4: {
        "label": "Part 4",
        "desc": "Bài giảng học thuật — điền ghi chú",
        "setting": "an academic LECTURE given by one lecturer to students, on a university-level topic.",
        "speakers": "exactly 1 speaker",
        "words": "750-900",
        "rate": "+5%",
        "groups": [("notes", 10)],
        "limit": "ONE WORD ONLY",
        "contexts": [
            "the history of glass making", "how birds navigate during migration", "the economics of fast fashion",
            "the design of earthquake-resistant buildings", "the decline of honeybee populations",
            "the psychology of habits", "the history of public libraries", "ocean acidification and shellfish",
            "the origins of written language", "urban heat islands", "the domestication of the horse",
            "the science of sleep and memory", "early sound recording technology", "the ecology of mangrove forests",
            "the use of drones in archaeology", "the history of the bicycle",
        ],
        "traps": "the lecturer qualifies statements, gives a common belief then corrects it, mentions a word "
                 "that sounds like the answer before the real answer; answers are concrete nouns or adjectives.",
    },
}

# Độ khó: phần chữ dặn AI viết kịch bản/câu hỏi + các ngưỡng CODE kiểm tra (không chỉ tin lời dặn).
#   rate      cộng thêm vào tốc độ đọc của Part (%)
#   gaps      khoảng lặng khi đổi người nói / cùng người nói (giây)
#   maxRepeat số lần tối đa đáp án điền từ được nói trong cả bài (None = không giới hạn)
#   copy      câu hỏi/dòng ghi chú chép ≥ copy từ liên tiếp của lời thoại → loại
#   overlap   tỉ lệ từ khoá tối đa của đáp án trắc nghiệm trùng với câu chứa đáp án (đáp án phải được nói khác đi)
#   extraNotes số câu điền ra dư (mức khó loại nhiều hơn nên ra dư nhiều hơn)
#   Part 1 là form (nhãn "Date of birth:", "Postcode:") vốn trùng chữ lời thoại → dòng form chỉ xét chép ≥5 từ
#   mapRels   số mốc kề dùng để tả vị trí một ô; mapArea: có nói góc/cạnh không; decoys: số ô nhiễu
LEVELS = {
    "standard": {
        "label": "Cơ bản · Band 5.5–6.5",
        "rate": 0, "gaps": (0.55, 0.3), "maxRepeat": None, "copy": 5, "overlap": 1.0,
        "mapRels": 2, "mapArea": True, "mapEntrance": True, "decoys": 2,
        "script": """- Key information is said clearly; a detail may be confirmed or repeated once.""",
        "questions": "",
    },
    "hard": {
        "label": "Chuẩn Cambridge · Band 7–7.5",
        "rate": 8, "gaps": (0.45, 0.25), "maxRepeat": 2, "copy": 4, "overlap": 0.6, "extraNotes": 6,
        "mapRels": 1, "mapArea": True, "mapEntrance": False, "decoys": 2,
        "script": """- Each answer is said ONCE. Staff must NOT read details back, and nobody summarises the information at the end.
- For most answers, another item of the SAME kind (another date, price, name, place, number) is mentioned nearby and then rejected or corrected.
- The words of the recording are not the words a candidate would expect: refer to things indirectly and with synonyms
  (but always say the names of places on a map exactly as given).""",
        "questions": """- Paraphrase: the question/row/option uses DIFFERENT words from the recording (synonyms, different structure); a candidate cannot just wait for the same words.
- Multiple choice: the correct option is a paraphrase of what is said; the wrong options use words that ARE heard in the recording.""",
    },
    "expert": {
        "label": "Nâng cao · Band 8+",
        "rate": 15, "gaps": (0.35, 0.2), "maxRepeat": 2, "copy": 3, "overlap": 0.45, "extraNotes": 8,
        "mapRels": 1, "mapArea": False, "mapEntrance": False, "decoys": 3,
        "script": """- Each answer is said exactly ONCE, often in the middle of a longer sentence. No reading back, no summary at the end.
- Almost every answer is preceded by a distractor of the same kind that is then rejected, corrected or qualified ("not the 14th, that's full — it'll have to be the 16th").
- Fast, natural speech: speakers occasionally interrupt or finish each other's sentences, use idioms and phrasal verbs, and express opinions indirectly or with hedging ("I'm not entirely convinced", "it's not as if it was a waste of time").
- Lectures and discussions use dense, lower-frequency academic vocabulary.
- Always say the names of places on a map exactly as given.""",
        "questions": """- Paraphrase completely: questions, rows and options share almost no content words with the line that gives the answer.
- Multiple choice and matching: every wrong option repeats words that ARE heard in the recording but states something the speaker does not mean; the correct option is an abstract paraphrase.
- Notes rows summarise the idea in different words, never a near-copy of the speaker's sentence.""",
    },
}
DEFAULT_LEVEL = "hard"

GROUP_SPEC = {
    "notes": """{{"type": "notes", "title": "short title of the form/notes", "rows": [
     {{"text": "Sub-heading", "heading": true}},
     {{"text": "label or note line with no gap (context)"}},
     {{"text": "label or note line with ONE gap ______", "answer": "word(s)", "alts": ["other acceptable spelling/format"], "line": <line number>, "evidence": "exact quote from that line", "explain": "..."}}
  ]}}
  Exactly {n} rows WITH a gap (questions), plus rows without a gap that give context, in the order of the recording.
  {notes_style}
  Word limit: {limit}. A full name is TWO words, so ask for the surname or first name only. "ONE WORD ONLY" means no numbers at all.
  The answer must be words the speaker actually SAYS in that line (a number may be written as digits).
  Put units and currency in the row text, not in the answer (e.g. "Cost: £ ______", answer "45").
  Each gap's row must make the answer unambiguous, but must not repeat the sentence of the recording word for word.
  Never mention the distractor or the corrected/wrong information in the row text (no "(originally ...)", no hints).""",
    "form": None,
    "table": """{{"type": "table", "title": "short title", "columns": ["heading 1", "heading 2", "heading 3"],
   "rows": [{{"cells": ["cell text", "cell with ONE gap ______", "cell text"], "answer": "word", "alts": [], "line": 12, "evidence": "exact quote", "explain": "..."}},
            {{"cells": ["cell text", "cell text", "cell text"]}}]}}
  A real IELTS table: 2-3 columns, {n}-{n2} rows; every row has exactly as many cells as columns; cells are short notes.
  Each row is a DIFFERENT item — never repeat the first cell of a previous row.
  Column headings are SPECIFIC attributes compared across the items (e.g. "Method | Advantage | Problem",
  "Place | Main feature | Recommendation") — never generic headings such as "Detail", "Information", "Item".
  A gap's answer must not appear in another cell of the same row.
  At least {n} rows contain ONE gap "______" (in any cell) with its answer; at most one gap per row. The gaps follow the
  order of the recording from top to bottom. Word limit: {limit}. "ONE WORD ONLY" means no numbers at all; the answer is a word the speaker SAYS, said only once in the recording.""",
    "flow": """{{"type": "flow", "title": "short title of the process", "steps": [
     {{"label": "Decide on sample", "text": "twelve students from the ______ department", "answer": "word", "alts": [], "line": 12, "evidence": "exact quote", "explain": "..."}},
     {{"label": "Analyse the results", "text": "a step with no gap"}}]}}
  A real IELTS flow-chart: {n2} steps in the order of the process; "label" is optional (a short stage name). Exactly {n}
  steps contain ONE gap "______" in "text", following the order of the recording. Word limit: {limit}. "ONE WORD ONLY" means no numbers at all; the answer is a word the speaker SAYS, said only once in the recording.
  A label must never contain the answer of its own step.""",
    "sentence": """{{"type": "sentence", "rows": [{{"text": "a complete sentence with ONE gap ______", "answer": "word", "alts": [], "line": <line number>, "evidence": "exact quote", "explain": "..."}}]}}
  Exactly {n} sentences, each with one gap, in the order of the recording. Word limit: {limit}. "ONE WORD ONLY" means no numbers at all; the answer is a word the speaker SAYS, said only once in the recording. Each sentence paraphrases the recording.""",
    "short": """{{"type": "short", "rows": [{{"text": "a short question, e.g. What will the students take to the museum? ______", "answer": "word(s)", "alts": [], "line": <line number>, "evidence": "exact quote", "explain": "..."}}]}}
  Short-answer questions: exactly {n} wh-questions (What / Which / Where / How many…), each ending with ONE gap ______, in the order of the recording. Word limit: {limit}. The answer is words the speaker SAYS. Paraphrase — do not copy the recording.""",
    "diagram": """{{"type": "diagram", "title": "what the diagram shows", "links": [[0, 1]], "rows": [
     {{"text": "part name", "r": 0, "c": 1, "shape": "box"}},
     {{"text": "part name with ONE gap ______", "r": 1, "c": 1, "shape": "tank", "answer": "word", "alts": [], "line": <line number>, "evidence": "exact quote", "explain": "..."}}]}}
  Diagram labelling: the speaker describes a device, machine or structure part by part. "rows" are its parts. """ + ld.PARTS_SPEC.replace('"parts"', '"rows"').replace('"label"', '"text"').replace("{", "{{").replace("}", "}}") + """
  Exactly {n} parts have a gap ______ (one per part) with its answer, numbered in the order they are described in the recording. Word limit: {limit}. "ONE WORD ONLY" means no numbers at all; the answer is a word the speaker SAYS.""",
    "mcq": """{{"type": "mcq", "questions": [{{"question": "...", "options": ["...", "...", "..."], "answer": "A|B|C", "line": <line number>, "evidence": "exact quote", "explain": "..."}}]}}
  Exactly {n} questions, 3 options each (A-C), exactly one correct. All three options must be mentioned or suggested in the recording; the two wrong ones are ruled out. Paraphrase — do not copy phrases from the recording.""",
    "multi": """{{"type": "multi", "question": "Which TWO ... ?", "options": ["...", "...", "...", "...", "..."], "answers": ["B", "D"], "lines": [<line>, <line>], "evidence": "exact quote for the first answer", "explain": "..."}}
  ONE item worth 2 marks: 5 options (A-E), exactly TWO correct. Wrong options are mentioned but rejected. Paraphrase.""",
    "matching": """{{"type": "matching", "question": "What does/do ... say about each ...? / Who suggests ...?", "options": ["option A", "option B", "...(5-6 options)"], "items": [{{"text": "item", "answer": "C", "line": <line>, "evidence": "exact quote", "explain": "..."}}]}}
  Exactly {n} items, 7 options (A-G); there are more options than items; each option used at most once. Options are paraphrased opinions/features.""",
    "map": """{{"type": "map", "items": [{{"text": "name of a place", "answer": "C", "line": <line>, "evidence": "exact quote", "explain": "..."}}]}}
  Exactly {n} items: places from the recording whose location is one of the LETTER cells in the map. The answer is that cell's letter. Never ask about a place that is already labelled on the map.""",
}

# Cấu trúc nhóm câu của từng Part — đề thật thay đổi giữa các đề (theo Cambridge IELTS 15–19).
# Code bốc 1 cấu trúc cho mỗi đề; kịch bản được viết thành từng đoạn theo đúng thứ tự các nhóm.
LAYOUTS = {
    1: [([("form", 10)], 0.3), ([("notes", 10)], 0.25), ([("notes", 5), ("table", 5)], 0.2),
        ([("form", 6), ("mcq", 4)], 0.2), ([("form", 6), ("short", 4)], 0.1)],
    2: [([("mcq", 5), ("map", 5)], 0.2), ([("map", 5), ("mcq", 5)], 0.1), ([("mcq", 4), ("matching", 6)], 0.15),
        ([("multi", 2), ("mcq", 3), ("matching", 5)], 0.15), ([("multi", 2), ("mcq", 4), ("map", 4)], 0.15),
        ([("mcq", 4), ("table", 6)], 0.1), ([("notes", 6), ("mcq", 4)], 0.15), ([("mcq", 5), ("diagram", 5)], 0.1),
        ([("mcq", 4), ("short", 6)], 0.07)],
    3: [([("mcq", 4), ("multi", 2), ("matching", 4)], 0.15), ([("multi", 2), ("mcq", 3), ("matching", 5)], 0.1),
        ([("mcq", 5), ("notes", 5)], 0.15), ([("mcq", 4), ("table", 6)], 0.15), ([("mcq", 4), ("flow", 6)], 0.15),
        ([("multi", 2), ("matching", 4), ("sentence", 4)], 0.1), ([("mcq", 5), ("matching", 5)], 0.1),
        ([("matching", 5), ("flow", 5)], 0.1), ([("mcq", 5), ("diagram", 5)], 0.07), ([("mcq", 5), ("short", 5)], 0.07)],
    4: [([("notes", 10)], 0.55), ([("mcq", 4), ("notes", 6)], 0.15), ([("flow", 5), ("notes", 5)], 0.1),
        ([("table", 5), ("notes", 5)], 0.1), ([("sentence", 5), ("notes", 5)], 0.1)],
}
# các dạng điền từ — đều lưu thành nhóm type "notes" với "format" khác nhau
FILL_KINDS = ("form", "notes", "table", "flow", "sentence", "short", "diagram")
SECTION_PURPOSE = {
    "form": "personal and booking details for form completion (names, numbers, dates, prices, addresses)",
    "notes": "factual details organised under 2-4 sub-topics, for note completion (features, causes, examples, numbers)",
    "table": "information about 3-5 parallel items (options, tests, places, periods), each with 2-3 attributes, for table completion",
    "flow": "a process or plan described step by step in order (stages of a project, a procedure, a historical development)",
    "sentence": "key facts and conclusions stated one after another, for sentence completion",
    "short": "specific facts (what to bring, which places, how many, who to contact) asked as short-answer questions",
    "diagram": "a description of a device, machine or structure, going through its parts one by one in a clear "
               "order (top to bottom, or following the flow of water/air/energy), saying where each part is",
    "mcq": "details and opinions for multiple-choice questions — for each, three possibilities are mentioned or "
           "suggested and two are ruled out",
    "multi": "a passage where FIVE things of one kind are mentioned (activities, problems, features, benefits…) and "
             "only TWO are confirmed or chosen; the others are rejected, not possible, or only considered",
    "matching": "a passage that goes through 5-7 items of the same kind (people, places, stages, activities) one by "
                "one, giving each a distinct feature, opinion or recommendation",
    "map": "the walk around the site, describing where the places on the plan are, in order",
}
BREAK_PAUSE_SEC = 20         # quãng nghỉ giữa Part 2/3 để đọc nhóm câu sau, như đề thật


def choose_layout(part_no: int) -> list:
    opts = LAYOUTS[part_no]
    return random.choices([o for o, _ in opts], weights=[w for _, w in opts])[0]


# Ra dư câu rồi giữ đúng số chuẩn sau khi loại câu lỗi — để mỗi Part đủ 10 câu như đề thật
EXTRA = {"notes": 4, "mcq": 2, "matching": 1, "map": 1}

INSTRUCTIONS = {
    "notes": "Complete the notes below. Write {limit} for each answer.",
    "mcq": "Choose the correct letter, A, B or C.",
    "multi": "Choose TWO letters, A–E.",
    "matching": "Choose the correct letter for each item. There are more options than you need.",
    "map": "Label the map/plan below. Choose the correct letter for each place.",
}
TYPE_LABEL = {"notes": "Note completion", "form": "Form completion", "table": "Table completion",
              "flow": "Flow-chart completion", "sentence": "Sentence completion", "mcq": "Multiple choice",
              "multi": "Choose TWO", "matching": "Matching", "map": "Map/plan labelling",
              "short": "Short-answer questions", "diagram": "Diagram labelling"}
FILL_WORD = {"form": "form", "notes": "notes", "table": "table", "flow": "flow-chart", "sentence": "sentences",
             "diagram": "diagram"}
NOTES_STYLE = {
    "form": "A FORM: rows are 'Label: value' lines (e.g. 'Name: Sarah ______', 'Date of arrival: ______'). No headings.",
    "notes": "NOTES with 2-4 sub-headings (rows with \"heading\": true, e.g. 'Equipment', 'Resources'); under each "
             "heading, short note lines. Note lines are phrases, not full sentences.",
}


def _kind(g: dict) -> str:
    """Dạng câu của nhóm: các dạng điền từ đều là type notes, phân biệt bằng format."""
    return g.get("format") or g["type"] if g["type"] == "notes" else g["type"]


def _demote(r: dict) -> dict:
    """Câu điền bị loại → thành dòng ngữ cảnh (điền sẵn đáp án) để bảng/sơ đồ không bị thủng ô."""
    keep = {k: r[k] for k in ("r", "c", "box", "heading", "label", "shape", "pid") if k in r}
    if "answer" in r:
        return {**keep, "text": r["text"].replace("______", r["answer"])}
    return {**keep, "text": r["text"]}

# Thang quy đổi IELTS Listening (40 câu) → band
BAND_TABLE = [(39, 9.0), (37, 8.5), (35, 8.0), (32, 7.5), (30, 7.0), (26, 6.5), (23, 6.0),
              (18, 5.5), (16, 5.0), (13, 4.5), (10, 4.0), (8, 3.5), (6, 3.0), (4, 2.5)]

# Giọng đọc: chủ yếu Anh/Úc như đề thật, xen giọng khác
VOICES = {
    "female": ["en-GB-SoniaNeural", "en-GB-LibbyNeural", "en-GB-MaisieNeural", "en-AU-NatashaNeural",
               "en-GB-HollieNeural", "en-NZ-MollyNeural", "en-US-JennyNeural", "en-CA-ClaraNeural"],
    "male": ["en-GB-RyanNeural", "en-GB-ThomasNeural", "en-AU-WilliamNeural", "en-IE-ConnorNeural",
             "en-NZ-MitchellNeural", "en-US-GuyNeural", "en-CA-LiamNeural"],
}
ANNOUNCER = "en-GB-RyanNeural"
GROQ_VOICES = {"female": ["hannah", "diana", "autumn"], "male": ["troy", "austin", "daniel"]}
GROQ_TTS_MODEL = "canopylabs/orpheus-v1-english"

_STOP = set("a an the of to in on at for and or but is are was were be been it this that with as by "
            "from i you we they he she my your our their his her its so do does did not no yes".split())


# ─── Tiện ích ────────────────────────────────────────────────────────────────

def _norm(s: str) -> str:
    s = str(s).lower().replace("’", "'").replace("‘", "'")
    s = re.sub(r"[^\w'£$%.:\s-]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", _norm(s))


def _copies(text: str, grams: set, n: int) -> bool:
    w = _words(text)
    for i in range(len(w) - n + 1):
        g = tuple(w[i:i + n])
        if g in grams and sum(x not in _STOP for x in g) >= 2:
            return True
    return False


def _line_text(lines: list, idx) -> Optional[str]:
    try:
        i = int(idx)
    except (TypeError, ValueError):
        return None
    return lines[i - 1]["text"] if 1 <= i <= len(lines) else None


def _find_line(lines: list, evidence: str, hint) -> Optional[int]:
    """Số dòng (1-based) chứa trích dẫn; ưu tiên dòng model khai báo."""
    ev = _norm(evidence)
    if len(ev) < 6:
        return None
    t = _line_text(lines, hint)
    if t is not None and ev in _norm(t):
        return int(hint)
    for i, ln in enumerate(lines, 1):
        if ev in _norm(ln["text"]):
            return i
    return None


def _answer_spoken(answer: str, line: str) -> bool:
    """Đáp án điền từ phải thật sự được nói ra trong dòng: viết liền, hoặc được đánh vần
    (J-A-M-I-E-S-O-N / J, A, M…)."""
    a, ln = _norm(answer), _norm(line)
    if a and re.search(rf"(?<![\w]){re.escape(a)}(?![\w])", ln):
        return True
    letters = re.sub(r"[^a-z]", "", a)
    spelled = re.sub(r"[^a-z]", "", " ".join(re.findall(r"\b[a-z]\b", ln)))
    return len(letters) >= 3 and letters in spelled


def _within_limit(answer: str, limit: Optional[str]) -> bool:
    # số điện thoại / mã bưu điện viết tách nhóm ("07741 926 380") vẫn là MỘT số
    answer = re.sub(r"(?<=\d) (?=\d)", "", answer.strip())
    toks = answer.split()
    nums = [t for t in toks if re.fullmatch(r"[£$]?\d[\d.,:/]*%?", t)]
    words = [t for t in toks if t not in nums]
    if limit == "ONE WORD ONLY":
        return len(words) == 1 and not nums
    if limit == "ONE WORD AND/OR A NUMBER":
        return len(words) <= 1 and len(nums) <= 1 and toks != []
    if limit == "NO MORE THAN TWO WORDS":
        return 1 <= len(words) <= 2 and not nums
    return 1 <= len(toks) <= 3


def _canon(s: str) -> str:
    """Chuẩn hoá để so đáp án điền từ: chữ thường, bỏ dấu câu cuối, 9:30 = 9.30, bỏ dấu phẩy
    hàng nghìn, bỏ ký hiệu tiền/%. Chính tả vẫn phải đúng như thi thật."""
    s = _norm(s).strip(" .,;")
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)
    s = re.sub(r"(?<=\d)[ -](?=\d)", "", s)          # 07741 926 380 = 07741926380
    s = re.sub(r"(?<=\d):(?=\d)", ".", s)
    s = re.sub(r"[£$%]", "", s)
    s = re.sub(r"^(a|an|the)\s+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def script_text(part: dict) -> str:
    names = {s["id"]: s["name"] for s in part["speakers"]}
    return "\n".join(f"[{i}] {names.get(ln['speaker'], ln['speaker'])}: {ln['text']}"
                     for i, ln in enumerate(part["lines"], 1))


def map_text(m: dict) -> str:
    grid = m["grid"]
    R, C = len(grid), len(grid[0])
    rows = [" | ".join(c or "(path)" for c in row) for row in grid]
    # Người làm bài nhìn hình là thấy ô kề; model đọc lưới chữ thì kém → liệt kê sẵn
    cells = []
    for i in range(R):
        for j in range(C):
            c = grid[i][j]
            if not re.fullmatch(r"[A-J]", c):
                continue
            ns = "north" if i == 0 else "south" if i == R - 1 else "middle"
            ew = "west" if j == 0 else "east" if j == C - 1 else ("centre" if j == C // 2 else
                                                                  "west half" if j < C // 2 else "east half")
            nb = []
            for (di, dj), d in _DIRS.items():
                if 0 <= i + di < R and 0 <= j + dj < C:
                    nb.append(f"{d}: {grid[i + di][j + dj] or 'path'}")
            cells.append(f"  {c}: {ns} row, {ew}; neighbours — " + ", ".join(nb))
    return (f"Map '{m.get('title', '')}' (north is at the top; the entrance is {m.get('entrance', '')}, "
            f"below column {C // 2 + 1}). Grid rows from north (top) to south (bottom), cells from west (left) to east (right):\n"
            + "\n".join(f"  row {i + 1}: {r}" for i, r in enumerate(rows))
            + "\nLettered cells:\n" + "\n".join(cells))


# ─── 1. Kịch bản ─────────────────────────────────────────────────────────────

def _gen_script(llm: LLM, part_no: int, context: str, level: str = DEFAULT_LEVEL,
                layout: Optional[list] = None) -> dict:
    spec = PARTS[part_no]
    lv = LEVELS[level]
    layout = layout or spec["groups"]
    map_n = next((n for t, n in layout if t == "map"), 0)
    needs_map = bool(map_n)
    plan = _gen_plan(llm, context, asked_n=map_n + EXTRA["map"], level=level) if needs_map else None
    sections = ""
    if len(layout) > 1:
        sections = "\nStructure — write the script in consecutive SECTIONS, in this order (questions follow the recording, " \
                   "so a later section must not go back to the topics of an earlier one):\n" + "\n".join(
                       f"  Section {i}: {SECTION_PURPOSE[t]}" for i, (t, _) in enumerate(layout, 1))
    map_rules = f"""
MAP: the students see this plan of the site (the letters are places they must identify):
{map_text(plan)}
The speaker must describe the location of these places, in this order, using ONLY the facts below (paraphrase them
naturally — e.g. "as you come in", "just past", "on your left", "tucked behind" — and never mention rows, cells, grids
or letters). Do not invent any other spatial relations:
{plan["facts"]}
You may also mention other places on the plan in passing.""" if needs_map else ""
    data = llm.json([
        {"role": "system", "content": "You are an experienced IELTS Listening test writer for Cambridge. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write the recording script for IELTS Listening {spec['label']}.
Context: {spec['setting']}
Situation: {context}
Speakers: {spec['speakers']}. Give each a realistic name (not famous), a gender and a role.
Length: {spec['words']} words of speech in total.

It must sound like a REAL IELTS recording, not a textbook dialogue:
- Natural spoken English: contractions, short reactions ("Right.", "Oh, I see."), hesitation ("um", "let me think"), occasional self-correction.
- Plenty of testable details spread evenly through the script, in a logical order.
- Distractors exactly like the real test: {spec['traps']}
- When something is corrected, the final version is unmistakable.
Difficulty: {lv['label']}.
{lv['script']}
- Write numbers as digits (e.g. 15, 9.30, £45) and spell names letter by letter as "J-A-M-I-E-S-O-N".
- Split speech into lines of 1-3 sentences; a monologue is split into many lines too.{sections}{map_rules}

Return JSON:
{{
  "title": "short title, e.g. 'Riverside Sports Centre — membership enquiry'",
  "topic": "2-4 word topic",
  "intro": "announcer sentence, e.g. 'You will hear a woman phoning a sports centre to ask about membership.'",
  "speakers": [{{"id": "A", "name": "...", "gender": "female|male", "role": "..."}}],
  "lines": [{{"speaker": "A", {'"section": 1, ' if sections else ''}"text": "..."}}]
}}"""},
    ], temperature=0.85, max_tokens=4500)

    speakers = []
    for s in (data.get("speakers") or [])[:3]:
        if isinstance(s, dict) and s.get("id"):
            g = "male" if str(s.get("gender")).lower().startswith("m") else "female"
            speakers.append({"id": str(s["id"]).strip(), "name": str(s.get("name") or s["id"]).strip(),
                             "gender": g, "role": str(s.get("role") or "").strip()})
    ids = {s["id"] for s in speakers}
    lines = []
    for ln in data.get("lines") or []:
        if not isinstance(ln, dict):
            continue
        text = re.sub(r"\s+", " ", str(ln.get("text") or "")).strip()
        sp = str(ln.get("speaker") or "").strip()
        if text and sp in ids:
            item = {"speaker": sp, "text": text}
            try:
                if sections and 1 <= int(ln.get("section")) <= len(layout):
                    item["section"] = int(ln["section"])
            except (TypeError, ValueError):
                pass
            lines.append(item)
    words = sum(len(ln["text"].split()) for ln in lines)
    if not speakers or len(lines) < 12 or words < 450:
        raise ValueError(f"{spec['label']}: kịch bản quá ngắn")
    out = {"part": part_no, "layout": [list(x) for x in layout], "title": str(data.get("title") or context).strip(),
           "topic": str(data.get("topic") or context).strip(),
           "intro": str(data.get("intro") or "").strip(), "speakers": speakers, "lines": lines}
    if needs_map:
        out["map"] = {k: v for k, v in plan.items() if k != "facts"}
    return out


_DIRS = {(-1, 0): "north", (1, 0): "south", (0, 1): "east", (0, -1): "west"}


def _gen_plan(llm: LLM, context: str, asked_n: int = 5, level: str = DEFAULT_LEVEL) -> dict:
    """Sơ đồ cho dạng điền nhãn: AI chỉ đặt tên địa điểm; CODE xếp lưới, chọn ô bị hỏi + ô
    gây nhiễu, đánh chữ và tự tính vị trí (góc, cạnh, ô kề, so với lối vào). Model hay tả
    sai vị trí nếu tự vẽ, nên kịch bản chỉ được diễn đạt lại đúng các "facts" này."""
    data = llm.json([
        {"role": "system", "content": "You design IELTS Listening map tasks. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Situation: {context}.
List 14 distinct places/facilities a visitor would find on this site (short names, 1-3 words, e.g. "Gift shop",
"Picnic area", "Bird hide"). Do NOT include the entrance or the car park entrance.
Return JSON: {{"title": "Plan of <site name>", "places": ["...", "..."]}}"""},
    ], temperature=0.9, max_tokens=400)
    names, seen = [], set()
    for x in data.get("places") or []:
        x = re.sub(r"\s+", " ", str(x)).strip()[:24]
        if x and _norm(x) not in seen and "entrance" not in _norm(x):
            seen.add(_norm(x))
            names.append(x)
    if len(names) < asked_n + 4:
        raise ValueError("Part 2: thiếu địa điểm cho sơ đồ")
    R, C = 3, 6
    cells = [(i, j) for i in range(R) for j in range(C)]
    # lối vào ở giữa cạnh nam → ô ngay trong lối vào để trống làm đường đi
    gate = (R - 1, C // 2)
    path = {gate} | set(random.sample([c for c in cells if c != gate], 3))
    spots = [c for c in cells if c not in path]
    names = names[:len(spots)]
    random.shuffle(names)
    grid = [[""] * C for _ in range(R)]
    pos = {}
    for (i, j), nm in zip(spots, names):
        grid[i][j] = nm
        pos[nm] = (i, j)
    def nbrs(nm):
        i, j = pos[nm]
        for (di, dj), d in _DIRS.items():
            if 0 <= i + di < R and 0 <= j + dj < C and grid[i + di][j + dj]:
                yield d, grid[i + di][j + dj]

    # mỗi ô bị hỏi phải kề ít nhất 1 địa điểm CÓ ghi tên → tả được vị trí duy nhất, rõ ràng
    for _ in range(300):
        asked = random.sample(names, asked_n)
        decoys = random.sample([n for n in names if n not in asked], LEVELS[level]["decoys"])
        hidden = set(asked) | set(decoys)
        if all(any(nb not in hidden for _d, nb in nbrs(a)) for a in asked):
            break
    else:
        raise ValueError("Part 2: không xếp được sơ đồ")
    letter_of, letters = {}, iter(LETTERS)
    for i in range(R):
        for j in range(C):
            if grid[i][j] in hidden:
                letter_of[grid[i][j]] = next(letters)
    shown = [[letter_of.get(c, c) for c in row] for row in grid]

    lv = LEVELS[level]
    rels = {}                                           # chữ cái → [(hướng, mốc)] để code tự kiểm

    def where(nm):
        i, j = pos[nm]
        ns = "north" if i == 0 else "south" if i == R - 1 else ""
        ew = "west" if j == 0 else "east" if j == C - 1 else ""
        area = (f"in the {ns}-{ew} corner" if ns and ew else f"on the {ns or ew} side" if ns or ew
                else "in the middle of the site")
        # "nằm ngay phía bắc của X" — X là ô kề ở phía NGƯỢC lại
        opposite = {"north": "south", "south": "north", "east": "west", "west": "east"}
        # mức khó hơn: ít mốc hơn → phải nghe đúng một câu chỉ đường, không có thông tin thừa để đoán
        used = [(opposite[d], nb) for d, nb in nbrs(nm) if nb not in hidden][:lv["mapRels"]]
        rels[letter_of[nm]] = used
        rel = [f"directly {d} of {nb}" for d, nb in used]
        if lv["mapEntrance"]:
            side = "straight ahead" if j == C // 2 else ("on the left (west)" if j < C // 2 else "on the right (east)")
            rel.append(f"{side} as you come in through the entrance (south)")
        return f"- {nm}: " + "; ".join(([area] if lv["mapArea"] else []) + rel)

    order = sorted(asked, key=lambda n: pos[n])         # mô tả theo một lộ trình hợp lý
    return {"title": str(data.get("title") or "Plan").strip()[:60], "entrance": "in the middle of the south side",
            "grid": shown, "key": {letter_of[n]: n for n in sorted(hidden, key=lambda n: letter_of[n])},
            "asked": [letter_of[n] for n in order], "facts": "\n".join(where(n) for n in order), "rels": rels}


# ─── 2. Câu hỏi ──────────────────────────────────────────────────────────────

def _section_ranges(part: dict) -> dict:
    """Đoạn kịch bản (theo nhóm câu) → (dòng đầu, dòng cuối). Chỉ dùng khi các đoạn nối tiếp nhau đúng thứ tự."""
    secs = [ln.get("section") for ln in part["lines"]]
    if len(_layout(part)) < 2 or any(x is None for x in secs) or secs != sorted(secs):
        return {}
    out = {}
    for i, x in enumerate(secs, 1):
        a, _ = out.get(x, (i, i))
        out[x] = (a, i)
    return out


def _gen_questions(llm: LLM, part: dict) -> list:
    spec = PARTS[part["part"]]
    lv = LEVELS[part.get("level") or DEFAULT_LEVEL]
    def one(t, n):
        if t in FILL_KINDS:
            n += min(lv.get("extraNotes", EXTRA["notes"]), n)
            tpl = GROUP_SPEC["notes" if t in ("form", "notes") else t]
            body = tpl.format(n=n, n2=n + 2, limit=spec["limit"] or "", notes_style=NOTES_STYLE.get(t, ""))
            if t == "form":
                body = body.replace('"type": "notes"', '"type": "form"')
        else:
            body = GROUP_SPEC[t].format(n=n + EXTRA.get(t, 0), limit=spec["limit"] or "")
        return f"- {TYPE_LABEL[t]}:\n  " + body
    ranges = _section_ranges(part)

    def where(i):
        r = ranges.get(i)
        return f"  ONLY use lines {r[0]}-{r[1]} for this group (section {i} of the script).\n" if r else ""
    specs = "\n\n".join(where(i) + one(t, n) for i, (t, n) in enumerate(_layout(part), 1))
    extra = ""
    if part.get("map"):
        key = ", ".join(f"{k} = {v}" for k, v in part["map"]["key"].items())
        extra = (f"\n\n=== MAP (letters are unlabelled places) ===\n{map_text(part['map'])}\n"
                 f"Letter key (hidden from students): {key}")
    data = llm.json([
        {"role": "system", "content": "You are an experienced IELTS Listening test writer for Cambridge. Return ONLY valid JSON."},
        {"role": "user", "content": f"""=== RECORDING SCRIPT: IELTS Listening {spec['label']} — {part['title']} (lines are numbered) ===
{script_text(part)}{extra}

Write the questions for this recording, one group per type below, in this order:
{specs}

Rules for EVERY question:
- Questions follow the order of the recording (line numbers increase), like the real test — inside each group AND
  across groups: every question of a group is answered AFTER all answers of the previous group (no overlap).
- "line": the number of the line where the answer is said. "evidence": copy character-by-character a part of that line (at least 6 words) that gives the answer.
- The answer must be the FINAL correct information (after any correction), and the question must be tempting for a candidate who hears the distractor.
- "explain": in VIETNAMESE, 1-2 sentences: why this is the answer and which distractor is wrong.
- Do not copy {lv['copy']} or more consecutive words from the script into a question, option or notes row (the answer itself excepted).
Difficulty: {lv['label']}.
{lv['questions']}
{"- Ask only about details said ONCE in the recording; never ask for a word that is repeated (e.g. the name of the venue or the topic itself)." if lv["maxRepeat"] else ""}

Return JSON: {{"groups": [ ...one object per type... ]}}"""},
    ], temperature=0.3, max_tokens=5000)
    return [g for g in data.get("groups") or [] if isinstance(g, dict)]


def _times_said(ans: str, script: str) -> int:
    """Số lần đáp án xuất hiện trong lời thoại (đánh vần J-A-M-I-E không tính là nói lại)."""
    return len(re.findall(r"(?<![\w'])" + re.escape(_norm(ans)) + r"(?![\w'])", script))


def _key_overlap(option: str, line: str) -> float:
    """Tỉ lệ từ khoá của phương án có mặt nguyên văn trong câu chứa đáp án. Phương án là
    ngày/số/giá hay chỉ 1 từ khoá thì không diễn đạt khác được → không xét."""
    ow = {w for w in _words(option) if w not in _STOP and len(w) > 2}
    if re.search(r"\d", option) or len(ow) < 2:
        return 0.0
    return len(ow & set(_words(line))) / len(ow)


def _copy_checks(part: dict, lv: dict) -> tuple[Callable[[str], bool], Callable[[str], bool]]:
    """(chép cho câu hỏi/phương án, chép cho dòng ghi chú). Dòng form Part 1 nới về 5 từ."""
    sw = _words(" ".join(ln["text"] for ln in part["lines"]))

    def checker(n):
        grams = {tuple(sw[i:i + n]) for i in range(len(sw) - n + 1)}
        return lambda t: _copies(t, grams, n)
    q = checker(lv["copy"])
    return q, (checker(5) if part["part"] == 1 else q)


def _paraphrase(llm: LLM, part: dict, groups: list) -> list:
    """AI viết câu hỏi hay chép lời thoại (dò chữ là ra) → gom các dòng/câu bị chép, nhờ viết
    lại bằng từ khác rồi CODE kiểm tra lại. Dòng nào vẫn chép thì _validate loại sau."""
    lv = LEVELS[part.get("level") or DEFAULT_LEVEL]
    if lv["overlap"] >= 1.0:
        return groups
    lines = part["lines"]
    n = lv["copy"]
    copied, row_copied = _copy_checks(part, lv)

    def line_of(q):
        ln = _find_line(lines, q.get("evidence"), q.get("line") or (q.get("lines") or [None])[0])
        return lines[ln - 1]["text"] if ln else ""

    todo = []                      # (getter, setter, kind, text, line)
    for g in groups:
        t = g.get("type")
        if t in FILL_KINDS:
            src = g.get("steps") if t == "flow" else g.get("rows")
            for r in src or []:
                if isinstance(r, dict) and r.get("answer") and t in ("table", "diagram"):
                    continue            # ô bảng: chữ nằm trong cells, để _validate kiểm tra
                if isinstance(r, dict) and r.get("answer"):
                    txt = re.sub(r"_{2,}", "______", str(r.get("text") or ""))
                    if txt.count("______") == 1 and any(row_copied(x) for x in txt.split("______")):
                        todo.append((r, "text", "notes row (keep exactly one ______ gap, same answer)", txt, line_of(r)))
        elif t in ("mcq", "multi"):
            for q in (g.get("questions") or []) if t == "mcq" else [g]:
                if not isinstance(q, dict):
                    continue
                if copied(str(q.get("question") or "")):
                    todo.append((q, "question", "question", q["question"], line_of(q)))
                opts = q.get("options") or []
                answers = [q.get("answer")] if t == "mcq" else (q.get("answers") or [])
                for a in answers:
                    k = "ABCDE".find(str(a or "").strip().upper()[:1])
                    if 0 <= k < len(opts):
                        o = re.sub(r"^[A-E][.)]\s+", "", str(opts[k]))
                        if copied(o) or _key_overlap(o, line_of(q)) > lv["overlap"]:
                            todo.append((opts, k, "correct option (same meaning, different words)", o, line_of(q)))
    if not todo:
        return groups
    todo = todo[:24]
    items = "\n".join(f"{i}. [{kind}] {txt}\n   recording: \"{ln}\"" for i, (_o, _k, kind, txt, ln) in enumerate(todo))
    try:
        data = llm.json([
            {"role": "system", "content": "You are an IELTS Listening test editor. Return ONLY valid JSON."},
            {"role": "user", "content": f"""These test items copy the recording word for word, so candidates just wait for the same words.
Rewrite each one so it keeps EXACTLY the same meaning and answer but uses different vocabulary and structure
(synonyms, nominalisation, active/passive). Never reuse {n} consecutive words of its recording line.
Keep names, numbers and technical terms that have no synonym. Keep it short, like a real IELTS item.

{items}

Return JSON: {{"items": {{"0": "rewritten text", "1": "..."}}}}"""},
        ], temperature=0.3, max_tokens=2500)
    except Exception as e:
        log.warning("paraphrase lỗi: %s", e)
        return groups
    got = data.get("items") if isinstance(data.get("items"), dict) else {}
    for i, (obj, key, kind, old, ln) in enumerate(todo):
        new = re.sub(r"\s+", " ", str(got.get(str(i)) or "")).strip()
        if not new:
            continue
        if kind.startswith("notes"):
            new = re.sub(r"_{2,}", "______", new)
            if new.count("______") != 1 or any(row_copied(x) for x in new.split("______")):
                continue
        elif copied(new) or (kind.startswith("correct") and _key_overlap(new, ln) > lv["overlap"]):
            continue
        obj[key] = new
    return groups


def _validate(groups: list, part: dict) -> list:
    spec = PARTS[part["part"]]
    lv = LEVELS[part.get("level") or DEFAULT_LEVEL]
    lines = part["lines"]
    copied, row_copied = _copy_checks(part, lv)
    script = _norm(" ".join(ln["text"] for ln in lines))
    wanted = [t for t, _ in _layout(part)]
    out = []
    for g in groups:
        t = g.get("type")
        if t not in wanted or any(_kind(o) == t for o in out):
            continue
        if t == "table":            # bảng → các ô phẳng có toạ độ r, c; đáp án gắn vào ô có chỗ trống
            flat, ncol = [], len(g.get("columns") or [])
            rows_in = [r for r in g.get("rows") or [] if isinstance(r, dict) and isinstance(r.get("cells"), list)]
            for i, row in enumerate(rows_in):
                cells = [re.sub(r"_{2,}", "______", str(c or "").strip()) for c in row["cells"]]
                cells = (cells + [""] * ncol)[:max(ncol, len(cells))]
                gaps = [j for j, c in enumerate(cells) if "______" in c]
                for j, c in enumerate(cells):
                    cell = {"text": c or " ", "r": i, "c": j}
                    if len(gaps) == 1 and j == gaps[0]:
                        cell.update({k: row[k] for k in ("answer", "alts", "line", "evidence", "explain") if k in row})
                    elif "______" in c:
                        continue
                    flat.append(cell)
            g = {**g, "rows": flat}
        elif t == "flow":           # sơ đồ quy trình → mỗi bước 1 hộp: nhãn (nếu có) + 1 dòng
            flat = []
            for i, st in enumerate(x for x in g.get("steps") or [] if isinstance(x, dict)):
                if str(st.get("label") or "").strip():
                    flat.append({"text": str(st["label"]).strip().rstrip(":") + ":", "box": i, "label": True})
                flat.append({**{k: st[k] for k in ("text", "answer", "alts", "line", "evidence", "explain") if k in st}, "box": i})
            g = {**g, "rows": flat}
        elif t == "diagram":        # sơ đồ → mỗi bộ phận 1 hàng có ô lưới r, c, hình; pid cố định để nối dây
            parts, links, nr, nc = ld.clean(g.get("rows"), g.get("links"))
            flat = []
            for i, x in enumerate(parts):
                src = x["src"]
                flat.append({**{k: src[k] for k in ("answer", "alts", "line", "evidence", "explain") if k in src},
                             "text": x["label"], "r": x["r"], "c": x["c"], "shape": x["shape"], "pid": i})
            g = {**g, "rows": flat, "links": links, "grid": [nr, nc]}
        base = lambda q, ln: {"line": ln, "evidence": str(q.get("evidence") or "").strip(),
                              "explain": str(q.get("explain") or "").strip()}
        if t in FILL_KINDS:
            rows, nq = [], 0
            for r in g.get("rows") or []:
                if not isinstance(r, dict) or not str(r.get("text") or "").strip():
                    continue
                pos = {k: r[k] for k in ("r", "c", "box", "label", "shape", "pid") if k in r}
                if r.get("heading") and t == "notes":
                    pos["heading"] = True
                text = re.sub(r"_{2,}", "______", str(r["text"]).strip())
                ans = re.sub(r"\s+", " ", str(r.get("answer") or "")).strip(" .,")
                if not ans:
                    if "______" not in text:
                        rows.append({**pos, "text": text})
                    elif t == "diagram":            # bộ phận có chỗ trống mà không có đáp án → giữ hình, bỏ chỗ trống
                        rows.append({**pos, "text": text.replace("______", "").strip(" -,:")})
                    continue
                cand = {**pos, "text": text, "answer": ans}
                ln = _find_line(lines, r.get("evidence"), r.get("line"))
                bad = (text.count("______") != 1 or ln is None or not _within_limit(ans, spec["limit"])
                       or any(_canon(x.get("answer", "")) == _canon(ans) for x in rows if "answer" in x)
                       or not _answer_spoken(ans, lines[ln - 1]["text"])
                       # mức khó: dòng ghi chú không được chép lời thoại; đáp án không được nhắc đi nhắc lại
                       or (lv["overlap"] < 1.0 and any(row_copied(side) for side in text.split("______")))
                       or (lv["maxRepeat"] and _times_said(ans, script) > lv["maxRepeat"]))
                if bad:
                    if t in ("table", "flow", "diagram") and text.count("______") == 1:
                        rows.append(_demote(cand))       # giữ ô cho bảng/sơ đồ khỏi thủng
                    continue
                alts = [re.sub(r"\s+", " ", str(a)).strip(" .,") for a in (r.get("alts") or []) if str(a).strip()]
                alts = [a for a in alts if _within_limit(a, spec["limit"]) and _canon(a) != _canon(ans)][:3]
                rows.append({**base(r, ln), **pos, "text": text, "answer": ans, "alts": alts})
                nq += 1
            if nq >= 3:
                grp = {"type": "notes", "format": t, "title": str(g.get("title") or "").strip(), "rows": rows,
                       "limit": spec["limit"]}
                if t == "diagram":
                    grp["links"], grp["grid"] = g.get("links") or [], g.get("grid") or [1, 1]
                if t == "table":
                    cols = [str(c).strip() for c in g.get("columns") or [] if str(c).strip()]
                    ncol = max([r["c"] for r in rows] + [0]) + 1
                    grp["columns"] = (cols + [""] * ncol)[:ncol]
                out.append(_compact(_in_order(grp, lines)))
        elif t in ("mcq", "matching", "map"):
            opts = []
            if t == "matching":
                opts = [str(o).strip() for o in g.get("options") or [] if str(o).strip()][:8]
                opts = [re.sub(r"^[A-G][.)]\s+", "", o) for o in opts]
                if len(opts) < 4:
                    continue
            if t == "map":
                by_name = {_norm(v): k for k, v in part["map"]["key"].items()}
            qs, used = [], set()
            for q in g.get("questions" if t == "mcq" else "items") or []:
                if not isinstance(q, dict):
                    continue
                ln = _find_line(lines, q.get("evidence"), q.get("line"))
                ans = str(q.get("answer") or "").strip().upper()[:1]
                if t == "map":      # đáp án lấy theo khoá của code, không tin chữ cái model ghi
                    ans = by_name.get(_norm(q.get("text") or ""), "")
                if ln is None or not ans:
                    continue
                if t == "mcq":
                    o = [re.sub(r"^[A-C][.)]\s+", "", str(x).strip()) for x in q.get("options") or []]
                    if len(o) != 3 or ans not in "ABC" or not q.get("question"):
                        continue
                    if copied(q["question"]) or copied(o["ABC".index(ans)]):
                        continue
                    if _key_overlap(o["ABC".index(ans)], lines[ln - 1]["text"]) > lv["overlap"]:
                        continue
                    qs.append({**base(q, ln), "question": str(q["question"]).strip(), "options": o, "answer": ans})
                else:
                    text = str(q.get("text") or "").strip()
                    if not text or ans in used:
                        continue
                    if ans not in LETTERS or (t == "matching" and LETTERS.index(ans) >= len(opts)):
                        continue
                    used.add(ans)
                    qs.append({**base(q, ln), "text": text, "answer": ans})
            qs.sort(key=lambda q: q["line"])
            if len(qs) >= (3 if t != "mcq" else 2):
                grp = {"type": t, "questions": qs}
                if t == "matching":
                    grp["question"] = str(g.get("question") or "").strip()
                    grp["options"] = opts
                out.append(grp)
        elif t == "multi":
            o = [re.sub(r"^[A-E][.)]\s+", "", str(x).strip()) for x in g.get("options") or []]
            ans = sorted({str(a).strip().upper()[:1] for a in g.get("answers") or []})
            ln = _find_line(lines, g.get("evidence"), (g.get("lines") or [None])[0])
            if len(o) != 5 or len(ans) != 2 or not set(ans) <= set("ABCDE") or ln is None or not g.get("question"):
                continue
            if any(copied(o["ABCDE".index(a)]) for a in ans):
                continue
            if any(_key_overlap(o["ABCDE".index(a)], lines[ln - 1]["text"]) > lv["overlap"] for a in ans):
                continue
            out.append({"type": t, "questions": [{**base(g, ln), "question": str(g["question"]).strip(),
                                                  "options": o, "answers": ans}]})
    return _enforce_order(out)


def _layout(part: dict) -> list:
    return [tuple(x) for x in (part.get("layout") or PARTS[part["part"]]["groups"])]


def _qline(q: dict) -> int:
    return q["line"]


def _compact(g: dict) -> dict:
    """Bảng / sơ đồ đúng cỡ đề thật: bỏ các hàng/hộp chỉ có chữ ngữ cảnh ở cuối, và hộp ngữ cảnh thừa
    khi sơ đồ quá 8 hộp; bảng thì gộp hàng lặp lại cùng mục ở cột đầu."""
    fmt = g.get("format")
    if fmt == "diagram":            # sơ đồ giữ nguyên mọi bộ phận (bỏ đi thì hình bị khuyết)
        return g
    if fmt not in ("table", "flow"):
        rows = list(g["rows"])
        while rows and "answer" not in rows[-1]:        # ngữ cảnh thừa sau câu cuối
            rows.pop()
        return {**g, "rows": rows}
    key = "r" if fmt == "table" else "box"
    # lộ đáp án: chữ đáp án nằm sẵn trong nhãn hộp / ô khác cùng hàng → bỏ câu đó (điền sẵn)
    ctx = {}
    for r in g["rows"]:
        if "answer" not in r:
            ctx.setdefault(r[key], []).append(_norm(r["text"]))
    def leaks(r):
        a = _norm(r["answer"])
        return bool(a) and any(re.search(rf"\b{re.escape(a)}\b", t) for t in ctx.get(r[key], []))
    g = {**g, "rows": [_demote(r) if "answer" in r and leaks(r) else r for r in g["rows"]]}
    units = []
    for r in g["rows"]:
        if not units or units[-1][0] != r[key]:
            units.append((r[key], []))
        units[-1][1].append(r)
    has_q = lambda u: any("answer" in r for r in u[1])
    while units and not has_q(units[-1]):
        units.pop()
    limit = 8 if fmt == "flow" else 6
    while len(units) > limit:
        idx = next((i for i in range(len(units) - 1, 0, -1) if not has_q(units[i])), None)
        if idx is None:
            break
        units.pop(idx)
    rows = []
    for i, (_, rs) in enumerate(units):
        rows += [{**r, key: i} for r in rs]
    return {**g, "rows": rows}


def _in_order(g: dict, lines: list) -> dict:
    """Câu điền phải theo thứ tự bài nghe, đọc từ trên xuống (bảng: trái → phải). Giữ dãy tăng dài nhất,
    câu lệch thứ tự thành dòng ngữ cảnh (điền sẵn) — không đảo dòng vì sẽ lệch tiêu đề / ô bảng."""
    if g.get("format") == "table":
        g = {**g, "rows": sorted(g["rows"], key=lambda r: (r["r"], r["c"]))}
    qs = [(i, r) for i, r in enumerate(g["rows"]) if "answer" in r]

    def key(r):
        pos = _norm(lines[r["line"] - 1]["text"]).find(_norm(r["answer"]))
        return (r["line"], pos if pos >= 0 else 0)
    keys = [key(r) for _, r in qs]
    best = [1] * len(qs); prev = [-1] * len(qs)
    for i in range(len(qs)):
        for j in range(i):
            if keys[j] < keys[i] and best[j] + 1 > best[i]:
                best[i], prev[i] = best[j] + 1, j
    keep, k = set(), (max(range(len(qs)), key=lambda i: best[i]) if qs else -1)
    while k >= 0:
        keep.add(qs[k][0]); k = prev[k]
    return {**g, "rows": [r if ("answer" not in r or i in keep) else _demote(r) for i, r in enumerate(g["rows"])]}


def _enforce_order(groups: list) -> list:
    """Đề thật: câu hỏi đi đúng thứ tự bài nghe, nhóm sau bắt đầu sau khi nhóm trước kết thúc.
    Xếp nhóm theo vị trí trong bài, rồi chọn điểm cắt giữa 2 nhóm kề nhau giữ được nhiều câu nhất."""
    if not groups:
        return groups
    groups = sorted(groups, key=lambda g: sorted(map(_qline, _questions_of(g)))[len(_questions_of(g)) // 2])
    out, lower = [], 0
    for i, g in enumerate(groups):
        qs = [q for q in _questions_of(g) if q["line"] >= lower]
        if i + 1 < len(groups):
            # mọi nhóm phía sau, không chỉ nhóm liền kề; hoà thì cắt sớm (1 câu lạc cuối bài không được nuốt cả nhóm sau)
            nxt = [q["line"] for g2 in groups[i + 1:] for q in _questions_of(g2)]
            cuts = sorted({q["line"] for q in qs})
            if cuts:
                best = max(cuts, key=lambda c: (sum(q["line"] <= c for q in qs) + sum(l > c for l in nxt), -c))
                qs = [q for q in qs if q["line"] <= best]
                lower = best + 1
        keep = {id(q) for q in qs}
        if g["type"] == "notes":
            g = {**g, "rows": [r if ("answer" not in r or id(r) in keep) else _demote(r) for r in g["rows"]]}
        else:
            g = {**g, "questions": [q for q in g["questions"] if id(q) in keep]}
        if _questions_of(g):
            out.append(g)
    return out


def _questions_of(g: dict) -> list:
    return [r for r in g["rows"] if "answer" in r] if g["type"] == "notes" else g["questions"]


_DIR_WORDS = {"north": ("north", "above", "top"), "south": ("south", "below", "bottom"),
              "east": ("east",), "west": ("west",)}


def _map_said(part: dict, letter: str) -> bool:
    """Sơ đồ do code dựng nên biết chắc vị trí: kịch bản có câu nhắc tên địa điểm cùng đúng
    mốc kề + hướng (trong câu đó hoặc câu kế) → câu hỏi bản đồ hợp lệ, không cần AI giải."""
    m = part.get("map") or {}
    name, rels = (m.get("key") or {}).get(letter), (m.get("rels") or {}).get(letter)
    if not name or not rels:
        return False
    texts = [_norm(ln["text"]) for ln in part["lines"]]
    for i, t in enumerate(texts):
        if _norm(name) not in t:
            continue
        win = t + " " + (texts[i + 1] if i + 1 < len(texts) else "")
        for d, nb in rels:
            if _norm(nb) in win and any(re.search(rf"\b{w}", win) for w in _DIR_WORDS[d]):
                return True
    return False


def _verify(llm: LLM, part: dict, groups: list) -> list:
    """Cho AI làm bài như thí sinh (đọc kịch bản, không thấy đáp án). Câu trả lời khác đáp án
    → câu mơ hồ hoặc đáp án sai → loại."""
    spec = PARTS[part["part"]]
    lines, key = [], {}
    for gi, g in enumerate(groups):
        if g.get("format") == "diagram":
            lines.append(f"Diagram for group {gi} ({g.get('title', '')}): " + "; ".join(
                f"{r['text']} (row {r['r']}, column {r['c']})" for r in g["rows"]))
        if g["type"] == "matching":
            lines.append(f"Options for group {gi}: " + "; ".join(f"{LETTERS[i]}. {o}" for i, o in enumerate(g["options"])))
        for qi, q in enumerate(_questions_of(g)):
            k = f"{gi}-{qi}"
            key[k] = q
            if g["type"] == "notes":
                lines.append(f"{k} [{g.get('limit') or spec['limit']}, words heard in the recording] {g.get('title', '')}: {q['text']}")
            elif g["type"] == "mcq":
                lines.append(f"{k} [A/B/C] {q['question']} " + " ".join(f"{'ABC'[i]}. {o}" for i, o in enumerate(q["options"])))
            elif g["type"] == "multi":
                lines.append(f"{k} [TWO letters, e.g. \"B,D\"] {q['question']} " + " ".join(f"{'ABCDE'[i]}. {o}" for i, o in enumerate(q["options"])))
            elif g["type"] == "matching":
                lines.append(f"{k} [option letter, group {gi}] {g.get('question', '')} — {q['text']}")
            else:
                lines.append(f"{k} [letter on the map] Where is: {q['text']}")
    if not key:
        return groups
    extra = f"\n\n=== MAP ===\n{map_text(part['map'])}" if part.get("map") else ""
    data = llm.json([
        {"role": "system", "content": "You are a careful IELTS candidate with band 9 listening. Return ONLY valid JSON."},
        {"role": "user", "content": f"""=== RECORDING TRANSCRIPT ===
{script_text(part)}{extra}

Answer each question from the recording. When a speaker corrects themselves or rejects an option, only the final information counts. For gaps, write the exact words heard.
{chr(10).join(lines)}

Return JSON: {{"answers": {{"<id>": "<answer>", ...}}}}"""},
    ], temperature=0.0, max_tokens=1500)
    got = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    out = []
    for gi, g in enumerate(groups):
        keep_ids = set()
        for qi, q in enumerate(_questions_of(g)):
            a = str(got.get(f"{gi}-{qi}") or "").strip()
            if g["type"] == "notes":
                ok = _canon(a) in {_canon(q["answer"]), *map(_canon, q.get("alts") or [])}
            elif g["type"] == "multi":
                ok = sorted(set(re.findall(r"[A-E]", a.upper()))) == q["answers"]
            else:
                ok = a.upper()[:1] == q["answer"] or (g["type"] == "map" and _map_said(part, q["answer"]))
            if ok:
                keep_ids.add(id(q))
        if g["type"] == "notes":
            rows = [r if ("answer" not in r or id(r) in keep_ids) else _demote(r) for r in g["rows"]]
            if sum("answer" in r for r in rows) >= 3:
                out.append({**g, "rows": rows})
        else:
            qs = [q for q in g["questions"] if id(q) in keep_ids]
            if qs and (len(qs) >= 2 or g["type"] == "multi"):
                out.append({**g, "questions": qs})
    return out


def build_part(llm_factory: Callable[[], LLM], part_no: int, context: str = "",
               progress: Optional[Callable[[str], None]] = None,
               level: str = DEFAULT_LEVEL) -> tuple[dict, list]:
    """Kịch bản + câu hỏi đã kiểm tra cho 1 Part. Thử lại nếu quá ít câu qua được kiểm tra."""
    spec = PARTS[part_no]
    llm = llm_factory()
    best, best_n, last_err = None, -1, None
    layout = choose_layout(part_no)
    for attempt in range(3):
        if attempt == 2 and best_n >= 9:       # lượt 3 chỉ khi 2 lượt đầu còn thiếu nhiều câu
            break
        ctx = context or random.choice(spec["contexts"])
        say = progress or (lambda _m: None)
        try:
            say(f"{spec['label']}: viết kịch bản…")
            part = _gen_script(llm, part_no, ctx, level, layout)
            part["level"] = level
            say(f"{spec['label']}: ra câu hỏi…")
            groups = _validate(_paraphrase(llm, part, _gen_questions(llm, part)), part)
            say(f"{spec['label']}: kiểm tra đáp án…")
            groups = _drop_context(_trim(_verify(llm, part, groups), _layout(part)))
        except Exception as e:                 # GPU trả JSON hỏng / kịch bản lỗi → thử lượt khác
            log.warning("%s lượt %d lỗi: %s", spec["label"], attempt + 1, e)
            last_err = e
            continue
        n = sum(_marks(g) for g in groups)
        if n > best_n:
            best, best_n = (part, groups), n
        if n >= 10:
            break
        if n < 8 and len(LAYOUTS[part_no]) > 1:     # cấu trúc này AI ra hụt câu → lượt sau đổi cấu trúc khác
            layout = choose_layout(part_no)
    if not best or best_n < 5:
        raise ValueError(f"{spec['label']}: AI ra câu hỏi chưa đạt yêu cầu, vui lòng tạo lại."
                         + (f" ({last_err})" if last_err and not best else ""))
    part, groups = best
    part["model"] = llm.last_model
    return part, groups


def _drop_context(groups: list) -> list:
    """Câu hỏi ngắn / hoàn thành câu: câu bị loại không giữ làm dòng ngữ cảnh (sẽ lộ đáp án như
    "Which day…? Monday") — bỏ hẳn, chỉ còn các câu hỏi thật."""
    return [{**g, "rows": [r for r in g["rows"] if "answer" in r]} if g.get("format") in ("short", "sentence") else g
            for g in groups]


def _trim(groups: list, spec: dict, target: int = 10) -> list:
    """Giữ đúng số câu chuẩn của mỗi nhóm (theo thứ tự trong bài nghe). Nhóm nào thiếu (vd. câu
    chọn 2 đáp án bị loại) thì lấy bù câu dư của nhóm khác để Part vẫn đủ 10 câu như đề thật."""
    want = dict(spec["groups"]) if isinstance(spec, dict) else dict(spec)
    keep = {}
    for g in groups:
        avail = len(_questions_of(g)) if g["type"] != "multi" else 1
        keep[_kind(g)] = min(avail, want.get(_kind(g), avail) if g["type"] != "multi" else 1)
    marks = lambda: sum(2 * v if t == "multi" else v for t, v in keep.items())
    for g in groups:
        if g["type"] == "multi":
            continue
        avail = len(_questions_of(g))
        while marks() < target and keep[_kind(g)] < avail:
            keep[_kind(g)] += 1
    out = []
    for g in groups:
        n = keep[_kind(g)]
        if g["type"] == "notes":
            # giữ n câu đầu; câu dư thành dòng ngữ cảnh ở bảng/sơ đồ, bỏ hẳn ở ghi chú/form/câu
            rows, k = [], 0
            for r in g["rows"]:
                if "answer" in r:
                    if k >= n:
                        if g.get("format") in ("table", "flow", "diagram"):
                            rows.append(_demote(r))
                        continue
                    k += 1
                rows.append(r)
            out.append({**g, "rows": rows})
        else:
            out.append({**g, "questions": g["questions"][:n]})
    return out


def _marks(g: dict) -> int:
    qs = _questions_of(g)
    return 2 * len(qs) if g["type"] == "multi" else len(qs)


# ─── 3. Giọng đọc ────────────────────────────────────────────────────────────

# ─── Chuẩn hoá chữ cho giọng đọc ─────────────────────────────────────────────
# Kịch bản giữ kiểu viết của đề (J-A-M-I-E-S-O-N, 07714 593826, 9.30, LE3 5BX) vì đáp án
# và lời thoại hiển thị dùng đúng dạng đó; riêng chữ đưa vào TTS phải đổi sang dạng "nói",
# nếu không máy đọc "dash", đọc 593826 thành "năm trăm chín mươi ba nghìn…" và nhịp số lệch nhau.
_DIGIT_WORD = dict(zip("0123456789", "oh one two three four five six seven eight nine".split()))
_UNIT_AFTER = re.compile(r"\s*(?:%|per\s?cent|km|kilo|met|mile|kg|gram|litre|liter|cm|mm|million|"
                         r"billion|thousand|degree|hour|minute|second|year|times)", re.I)


def _spell(chars: str, sep: str = " ") -> str:
    """Đọc từng ký tự: số thành chữ (0 → oh), chữ cái tách bằng dấu phẩy cho đều nhịp."""
    out = []
    for c in chars:
        if c.isdigit():
            out.append(_DIGIT_WORD[c])
        elif c.isalpha():
            out.append(c.upper() + ",")
    return sep.join(out).rstrip(",")


def _spell_group(m: re.Match) -> str:
    return ", ".join(_spell(g) for g in re.split(r"[\s-]+", m.group(0)) if g)


def _time(m: re.Match) -> str:
    h, mm = m.group(1), m.group(2)
    if _UNIT_AFTER.match(m.string, m.end()):        # 3.75 metres, 1.25 million → số thập phân
        return m.group(0)
    if mm == "00":
        return h if re.match(r"\s*[ap]\.?m\b", m.string[m.end():], re.I) else f"{h} o'clock"
    return f"{h} oh {_DIGIT_WORD[mm[1]]}" if mm[0] == "0" else f"{h} {mm}"


def _say(text: str) -> str:
    t = text.replace("…", ", ").replace("...", ", ")
    t = re.sub(r"\s+[—–]\s+|\s+-\s+|[—–]", ", ", t)                       # gạch ngang câu → ngắt nhịp
    # đánh vần bằng gạch nối: D-A-N-I-E-L, 0-7-7-1-4, N-G
    t = re.sub(r"\b[A-Za-z0-9](?:-[A-Za-z0-9])+\b",
               lambda m: _spell(m.group(0).replace("-", ""), ", " if re.search("[A-Za-z]", m.group(0)) else " "), t)
    # số điện thoại / dãy số dài: 07714 593826, 0116 248 7730 → đọc từng chữ số, nghỉ giữa các nhóm
    t = re.sub(r"(?<![\d£$€.,])\b(?:0\d{2,}(?:[ -]\d{2,})*|\d{3,}(?:[ -]\d{3,})+)\b(?![.,]\d)", _spell_group, t)
    # mã bưu điện Anh: LE3 5BX → "L, E, three, five B, X" (nghỉ giữa hai nửa)
    t = re.sub(r"\b[A-Z]{1,2}\d[A-Z\d]? \d[A-Z]{2}\b", lambda m: ", ".join(_spell(h) for h in m.group(0).split()), t)
    # mã có cả chữ in hoa lẫn số: LE3 5BX, NG24, AB1234 → đánh vần
    t = re.sub(r"\b(?=[A-Z\d]*\d)(?=[A-Z\d]*[A-Z])[A-Z\d]{2,}\b", lambda m: _spell(m.group(0), " "), t)
    # giờ: 8.00 → 8 o'clock, 9.30 → 9 30, 7.05 → 7 oh five (không đụng giá £4.50)
    t = re.sub(r"(?<![£$€\d.])\b(1\d|2[0-3]|[1-9])[.:]([0-5]\d)\b(?!\.?\d)", _time, t)
    t = re.sub(r"\b(\d+)-(\d+)\b", r"\1 to \2", t)                        # 15-20 → 15 to 20
    return re.sub(r"\s*,(\s*,)+", ",", re.sub(r"\s{2,}", " ", t)).strip(" ,")


def _decode(data: bytes) -> array.array:
    import miniaudio
    d = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1,
                         sample_rate=SAMPLE_RATE)
    return array.array("h", d.samples)


async def _edge(text: str, voice: str, rate: str) -> bytes:
    import edge_tts
    buf = bytearray()
    async for ch in edge_tts.Communicate(text, voice, rate=rate).stream():
        if ch["type"] == "audio":
            buf += ch["data"]
    if not buf:
        raise RuntimeError("edge-tts trả về rỗng")
    return bytes(buf)


def _groq_tts(text: str, voice: str) -> bytes:
    keys = [v for k, v in sorted(os.environ.items()) if k.startswith("GROQ_API_KEY") and v]
    last = None
    for key in keys:
        try:
            r = httpx.post("https://api.groq.com/openai/v1/audio/speech",
                           headers={"Authorization": f"Bearer {key}"}, timeout=60,
                           json={"model": GROQ_TTS_MODEL, "voice": voice, "input": text, "response_format": "wav"})
            r.raise_for_status()
            return r.content
        except Exception as e:      # hết hạn mức key này → thử key khác
            last = e
    raise RuntimeError(f"Groq TTS lỗi: {last}")


def _chunks(text: str, limit: int = 180) -> list[str]:
    """Groq Orpheus giới hạn input ~200 ký tự → cắt theo câu, câu quá dài thì cắt theo dấu phẩy/từ."""
    pieces = []
    for sent in re.split(r"(?<=[.!?])\s+", text):
        while len(sent) > limit:
            cut = max(sent.rfind(", ", 0, limit), sent.rfind(" ", 0, limit))
            cut = cut if cut > 40 else limit
            pieces.append(sent[:cut + 1].strip())
            sent = sent[cut + 1:].strip()
        if sent:
            pieces.append(sent)
    out, cur = [], ""
    for s in pieces:
        if cur and len(cur) + len(s) + 1 > limit:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    return out + ([cur] if cur else [])


# giọng edge-tts vừa hỏng (vd. en-IE-EmilyNeural cuối 2026) → 10 phút tới khỏi thử lại từng câu;
# có hạn để một lần mạng chập chờn không khoá giọng mãi trong tiến trình server
_DEAD_VOICES: dict = {}


async def _speak(text: str, voice: str, gender: str, rate: str, sem: asyncio.Semaphore) -> array.array:
    async with sem:
        for i in range(0 if time.time() - _DEAD_VOICES.get(voice, 0) < 600 else 4):
            try:
                return _decode(await _edge(text, voice, rate))
            except Exception as e:
                log.warning("edge-tts lỗi (%s, lần %d): %s — %r", voice, i + 1, e, text[:80])
                await asyncio.sleep(2 * (i + 1))
        _DEAD_VOICES[voice] = time.time()
    gv = GROQ_VOICES[gender][hash(voice) % len(GROQ_VOICES[gender])]
    pcm = array.array("h")
    for c in _chunks(text):
        pcm.extend(_decode(await asyncio.to_thread(_groq_tts, c, gv)))
    return pcm


def _assign_voices(parts: list[dict]) -> None:
    for part in parts:
        pools = {g: random.sample(v, len(v)) for g, v in VOICES.items()}
        for s in part["speakers"]:
            pool = pools[s["gender"]]
            s["voice"] = pool.pop(0) if pool else VOICES[s["gender"]][0]


def _silence(sec: float) -> array.array:
    return array.array("h", bytes(2 * int(sec * SAMPLE_RATE)))


def _encode_mp3(pcm: array.array) -> bytes:
    import lameenc
    enc = lameenc.Encoder()
    enc.set_bit_rate(48)
    enc.set_in_sample_rate(SAMPLE_RATE)
    enc.set_channels(1)
    enc.set_quality(2)
    return enc.encode(pcm.tobytes()) + enc.flush()


def _instructions(g: dict, spec: dict, a: int, b: int, part: dict) -> str:
    """Câu hướng dẫn đúng kiểu đề thật (Cambridge)."""
    t = _kind(g)
    if t == "diagram":
        return f"Label the diagram below. Write {g.get('limit') or spec['limit']} for each answer."
    if t == "short":
        return f"Answer the questions below. Write {g.get('limit') or spec['limit']} for each answer."
    if t in FILL_KINDS or t == "notes":
        return f"Complete the {FILL_WORD.get(t, 'notes')} below. Write {g.get('limit') or spec['limit']} for each answer."
    if t == "mcq":
        return "Choose the correct letter, A, B or C."
    if t == "multi":
        return "Choose TWO letters, A–E."
    if t == "matching":
        last = LETTERS[len(g["options"]) - 1]
        k = len(_questions_of(g))
        words = {3: "THREE", 4: "FOUR", 5: "FIVE", 6: "SIX", 7: "SEVEN"}.get(k, str(k))
        return f"Choose {words} answers from the box and write the correct letter, A–{last}, next to Questions {a}–{b}."
    if t == "map":
        cells = sorted((part.get("map") or {}).get("key", {}).keys())
        last = cells[-1] if cells else "I"
        return f"Label the plan below. Write the correct letter, A–{last}, next to Questions {a}–{b}."
    return INSTRUCTIONS[t].format(limit=spec["limit"] or "")


def _first_q(groups: list) -> int:
    for g in groups:
        for q in _questions_of(g):
            return q["n"]
    return 1


def _last_q(groups: list) -> int:
    n = 1
    for g in groups:
        for q in _questions_of(g):
            n = q["n"] + (1 if g["type"] == "multi" else 0)
    return n


def _break_point(part: dict, groups: list) -> Optional[dict]:
    """Part 2/3 của đề thật có quãng nghỉ giữa bài ở ranh giới 2 nhóm câu (gần câu thứ 5 nhất).
    Trả {line: chỉ số dòng bắt đầu nửa sau, before: (a,b), after: (c,d)} hoặc None."""
    if part["part"] not in (2, 3) or len(groups) < 2:
        return None
    best = None
    for i in range(1, len(groups)):
        prev_last, nxt_first = _last_q(groups[:i]), _first_q(groups[i:])
        prev_line = max(q["line"] for g in groups[:i] for q in _questions_of(g))
        nxt_line = min(q["line"] for g in groups[i:] for q in _questions_of(g))
        if nxt_line <= prev_line:
            continue
        score = abs((prev_last - _first_q(groups) + 1) - 5)
        if best is None or score < best[0]:
            best = (score, {"line": prev_line, "before": (_first_q(groups), prev_last),
                            "after": (nxt_first, _last_q(groups))})
    return best[1] if best else None


async def _render_part(part: dict, groups: list, sem: asyncio.Semaphore) -> None:
    """Tạo audio cho 1 Part: lời dẫn → hội thoại (mỗi người một giọng) → lời kết.
    Ghi mốc start/end (giây) cho từng dòng."""
    lv = LEVELS[part.get("level") or DEFAULT_LEVEL]
    rate = f"{int(PARTS[part['part']]['rate'].strip('%')) + lv['rate']:+d}%"
    gap_change, gap_same = lv["gaps"] if part.get("level") else (0.55, 0.3)
    voice = {s["id"]: (s["voice"], s["gender"]) for s in part["speakers"]}
    label = PARTS[part["part"]]["label"]
    brk = _break_point(part, groups)
    first_block = brk["before"] if brk else (_first_q(groups), _last_q(groups))
    intro = (f"{label}. {part['intro']} "
             f"Now listen carefully and answer questions {first_block[0]} to {first_block[1]}.")
    tasks = [_speak(_say(intro), ANNOUNCER, "male", "+0%", sem)]
    tasks += [_speak(_say(ln["text"]), *voice[ln["speaker"]], rate, sem) for ln in part["lines"]]
    tasks.append(_speak(f"That is the end of {label}.", ANNOUNCER, "male", "+0%", sem))
    if brk:
        a, b = brk["after"]
        what = "talk" if part["part"] == 2 else "discussion"
        tasks.append(_speak(f"Before you hear the rest of the {what}, you have some time to look at questions {a} to {b}.",
                            ANNOUNCER, "male", "+0%", sem))
        tasks.append(_speak(f"Now listen and answer questions {a} to {b}.", ANNOUNCER, "male", "+0%", sem))
    clips = await asyncio.gather(*tasks)
    n_lines = len(part["lines"])

    pcm = array.array("h")
    pcm.extend(clips[0]); pcm.extend(_silence(1.2))
    prev = None
    for i, (ln, clip) in enumerate(zip(part["lines"], clips[1:n_lines + 1])):
        if brk and i == brk["line"]:          # quãng nghỉ giữa Part: đọc trước nhóm câu sau
            pcm.extend(_silence(1.0)); pcm.extend(clips[n_lines + 2]); pcm.extend(_silence(BREAK_PAUSE_SEC))
            pcm.extend(clips[n_lines + 3]); pcm.extend(_silence(1.0))
            part["break"] = {"at": round(len(pcm) / SAMPLE_RATE, 2), "questions": list(brk["after"]),
                             "pause": BREAK_PAUSE_SEC}
            prev = None
        # đổi người nói thì nghỉ lâu hơn một chút, như thu âm thật
        if prev is not None:
            pcm.extend(_silence(gap_change if ln["speaker"] != prev else gap_same))
        ln["start"] = round(len(pcm) / SAMPLE_RATE, 2)
        pcm.extend(clip)
        ln["end"] = round(len(pcm) / SAMPLE_RATE, 2)
        prev = ln["speaker"]
    pcm.extend(_silence(1.0)); pcm.extend(clips[n_lines + 1]); pcm.extend(_silence(0.5))

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.mp3"
    (AUDIO_DIR / name).write_bytes(_encode_mp3(pcm))
    part["audio"] = name
    part["duration"] = round(len(pcm) / SAMPLE_RATE, 1)


# ─── 4. Ghép đề ──────────────────────────────────────────────────────────────

def generate(llm_factory: Callable[[], LLM], mode: str = "full", topic_hint: str = "",
             progress: Optional[Callable[[int, str], None]] = None, level: str = DEFAULT_LEVEL) -> dict:
    """mode: "full" (4 Part, 40 câu) hoặc "1".."4" (luyện 1 Part).
    progress(pct, message) được gọi từ nhiều thread."""
    part_nos = [1, 2, 3, 4] if mode == "full" else [int(mode)]
    level = level if level in LEVELS else DEFAULT_LEVEL
    hint = (topic_hint or "").strip()[:120]
    say = progress or (lambda _p, _m: None)
    done, t0 = [0], time.time()
    total_steps = len(part_nos) * 3                        # 3 bước AI mỗi Part (≈ 80% thời gian)

    def tick(msg: str):
        done[0] += 1
        say(min(78, 2 + int(done[0] / total_steps * 76)), msg)

    say(2, "Đang viết kịch bản…")
    with ThreadPoolExecutor(max_workers=len(part_nos)) as ex:
        futs = [ex.submit(build_part, llm_factory, p, hint if mode != "full" else "", tick, level) for p in part_nos]
        built = [f.result() for f in futs]

    # đánh số như đề thật: Part 1 = câu 1–10, Part 2 = 11–20 … (luyện 1 Part cũng giữ đúng số của Part đó)
    parts, total = [], 0
    for part, groups in built:
        spec = PARTS[part["part"]]
        n = (part["part"] - 1) * 10 + 1
        for g in groups:
            first = n
            for q in _questions_of(g):
                q["n"] = n
                n += 2 if g["type"] == "multi" else 1
            total += n - first
            g["instructions"] = _instructions(g, spec, first, n - 1, part)
        part["groups"] = groups
        parts.append(part)

    say(80, "Đang thu âm giọng đọc…")
    _assign_voices(parts)

    async def render_all():
        sem = asyncio.Semaphore(6)       # dùng chung cả đề — gửi dồn quá nhiều thì edge-tts hay ngắt
        await asyncio.gather(*(_render_part(p, p["groups"], sem) for p in parts))
    asyncio.run(render_all())
    say(98, "Đang lưu đề…")

    title = parts[0]["title"] if len(parts) == 1 else f"Listening Test — {parts[3]['topic'] if len(parts) == 4 else parts[0]['topic']}"
    return {
        "mode": mode, "level": level, "title": title, "topic": " · ".join(p["topic"] for p in parts),
        "parts": parts, "total": total, "readingTime": READING_TIME_SEC,
        "model": next((p.get("model") for p in parts if p.get("model")), None),
        "genSeconds": round(time.time() - t0),
    }


def audio_files(data: dict) -> list[Path]:
    return [AUDIO_DIR / p["audio"] for p in data.get("parts") or [] if p.get("audio")]


def public_view(data: dict) -> dict:
    """Bản gửi khi chưa nộp bài: giấu đáp án, trích dẫn, giải thích và CẢ lời thoại."""
    hidden = {"answer", "answers", "alts", "evidence", "explain", "line"}

    def strip_q(q):
        return {k: v for k, v in q.items() if k not in hidden}

    parts = []
    for p in data.get("parts") or []:
        groups = []
        for g in p["groups"]:
            if g["type"] == "notes":
                groups.append({**g, "rows": [strip_q(r) for r in g["rows"]]})
            else:
                groups.append({**g, "questions": [strip_q(q) for q in g["questions"]]})
        m = p.get("map")
        parts.append({"part": p["part"], "title": p["title"], "duration": p.get("duration"),
                      "map": {k: v for k, v in m.items() if k not in ("key", "rels")} if m else None, "groups": groups})
    return {**data, "parts": parts}


# ─── 5. Chấm ─────────────────────────────────────────────────────────────────

def band_for(score: int, total: int) -> float:
    if not total:
        return 0.0
    scaled = round(score / total * 40)
    for threshold, band in BAND_TABLE:
        if scaled >= threshold:
            return band
    return 2.0 if scaled > 0 else 0.0


def grade(data: dict, answers: dict) -> dict:
    items, by_part = [], {}
    for p in data.get("parts") or []:
        for g in p["groups"]:
            limit = g.get("limit") or PARTS[p["part"]]["limit"]
            for q in _questions_of(g):
                given = str(answers.get(str(q["n"])) or "").strip()
                if g["type"] == "notes":
                    ok = bool(given) and _within_limit(given, limit) and \
                        _canon(given) in {_canon(q["answer"]), *map(_canon, q.get("alts") or [])}
                    marks = [ok]
                elif g["type"] == "multi":
                    picked = set(re.findall(r"[A-E]", given.upper()))
                    hit = len(picked & set(q["answers"])) if len(picked) <= 2 else 0
                    marks = [hit >= 1, hit >= 2]
                else:
                    marks = [given.upper()[:1] == q["answer"]]
                for i, ok in enumerate(marks):
                    items.append({"n": q["n"] + i, "part": p["part"], "type": g["type"], "given": given,
                                  "correct": bool(ok)})
    for it in items:
        s = by_part.setdefault(str(it["part"]), {"correct": 0, "total": 0})
        s["total"] += 1
        s["correct"] += it["correct"]
    score, total = sum(it["correct"] for it in items), len(items)
    return {"score": score, "total": total, "band": band_for(score, total), "items": items, "byPart": by_part}
