"""
"Gặp lại trong ngữ cảnh": AI viết một đoạn văn mới (mỗi lần một thể loại, một chủ đề) lồng
4–8 từ đang ôn, để mỗi từ được gặp trong nhiều văn bản khác nhau rồi điền lại từ trí nhớ.

AI hay quên từ, đổi sang từ đồng nghĩa hoặc dùng sai nghĩa → CODE kiểm tra từng từ có thật
trong đoạn văn (cho phép chia dạng), từ nào thiếu thì bắt sửa 1 lần, vẫn thiếu thì bỏ khỏi bài.
"""
from __future__ import annotations

import random
import re
from typing import Optional

from writing_practice import LLM

GENRES = {
    "news": ("Bản tin", "a short news report"),
    "lecture": ("Bài giảng", "an excerpt from a university lecture (spoken style, addressing students)"),
    "email": ("Email công việc", "a work email between colleagues"),
    "magazine": ("Tạp chí", "a magazine feature article"),
    "reading": ("Đoạn Reading IELTS", "a paragraph in the style of an IELTS Academic Reading passage"),
    "podcast": ("Podcast", "a transcript excerpt from a podcast conversation between two hosts (label them A: and B:)"),
    "blog": ("Blog trải nghiệm", "a personal blog post about an experience"),
    "report": ("Báo cáo khảo sát", "a summary of a survey report"),
}

TOPICS = [
    "city transport", "remote work", "climate and farming", "space exploration", "online shopping",
    "museums and heritage", "public health", "children's education", "tourism", "artificial intelligence",
    "sport and fitness", "food waste", "housing", "language learning", "wildlife conservation",
    "social media", "renewable energy", "ageing population", "the history of an invention", "volunteering",
    "water shortages", "sleep science", "fashion industry", "small businesses", "music festivals",
]

# Động từ bất quy tắc hay gặp trong cụm từ (take part in → took part in)
_IRREGULAR = {
    "be": "is are was were been being am", "have": "has had having", "do": "does did done doing",
    "go": "goes went gone going", "take": "takes took taken taking", "make": "makes made making",
    "give": "gives gave given giving", "get": "gets got gotten getting", "come": "comes came coming",
    "bring": "brings brought bringing", "keep": "keeps kept keeping", "hold": "holds held holding",
    "run": "runs ran running", "set": "sets setting", "put": "puts putting", "fall": "falls fell fallen falling",
    "break": "breaks broke broken breaking", "draw": "draws drew drawn drawing", "think": "thinks thought thinking",
    "find": "finds found finding", "lead": "leads led leading", "leave": "leaves left leaving",
    "see": "sees saw seen seeing", "say": "says said saying", "tell": "tells told telling",
    "stand": "stands stood standing", "pay": "pays paid paying", "lay": "lays laid laying",
    "build": "builds built building", "spend": "spends spent spending", "grow": "grows grew grown growing",
    "rise": "rises rose risen rising", "seek": "seeks sought seeking", "undergo": "undergoes underwent undergone undergoing",
    "withdraw": "withdraws withdrew withdrawn withdrawing", "overcome": "overcomes overcame overcoming",
    "undertake": "undertakes undertook undertaken undertaking", "arise": "arises arose arisen arising",
    "bear": "bears bore borne bearing", "strike": "strikes struck striking", "deal": "deals dealt dealing",
    "mean": "means meant meaning", "catch": "catches caught catching", "teach": "teaches taught teaching",
    "buy": "buys bought buying", "sell": "sells sold selling", "feel": "feels felt feeling",
    "shed": "sheds shedding", "cut": "cuts cutting", "hit": "hits hitting", "spread": "spreads spreading",
}
_FILLERS = {"one's", "someone's", "somebody's", "sb's", "sb", "sth", "someone", "something", "oneself", "smb"}
_POSSESSIVE = {"my", "your", "his", "her", "its", "our", "their", "one's", "someone's"}


def _forms(tok: str) -> set:
    t = tok.lower()
    out = {t, t + "s", t + "es", t + "d", t + "ed", t + "ing", t + "er", t + "ers", t + "ly"}
    if t.endswith("e"):
        out |= {t[:-1] + "ing", t[:-1] + "ed"}
    if t.endswith("y") and len(t) > 2:
        out |= {t[:-1] + "ies", t[:-1] + "ied"}
    if len(t) >= 3 and re.match(r".*[^aeiou][aeiou][bdgklmnprt]$", t):
        out |= {t + t[-1] + "ed", t + t[-1] + "ing"}
    if t in _IRREGULAR:
        out |= set(_IRREGULAR[t].split())
    return out


def _tokens(s: str) -> list:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", re.sub(r"\(.*?\)", " ", s.lower().replace("’", "'")))


_BE = set(_IRREGULAR["be"].split()) | {"be", "'s", "'re", "'m"}
_LEAD = {"i", "i'm", "we", "we're", "you", "you're", "it", "it's", "this", "that", "there", "there's", "to"}


def _surface_ok(word: str, surface: str) -> bool:
    """surface có phải một dạng chia của word không. Cụm: mỗi token khớp hoặc là dạng chia; chỗ giữ
    chỗ (one's/sb) khớp với từ bất kỳ; "to"/đại từ đứng đầu cụm được bỏ ("I'm pulling out all the
    stops" → "we're pulling out all the stops", "to spearhead a project" → "spearheaded a project")."""
    wt = _tokens(word)
    variants = [wt]
    while len(variants[-1]) > 1 and variants[-1][0] in _LEAD | _BE:
        variants.append(variants[-1][1:])
    st = _tokens(surface)
    svars = [st]
    while len(svars[-1]) > 1 and svars[-1][0] in _LEAD | _BE:
        svars.append(svars[-1][1:])
    return any(_match(v, x) for v in variants for x in svars)


def _match(wt: list, st: list) -> bool:
    if not wt or not st or len(st) > len(wt) + 2:
        return False
    i = j = 0
    while i < len(wt) and j < len(st):
        w, s = wt[i], st[j]
        if w in _FILLERS:
            # one's → her/their; sb/sth → một cụm danh từ ngắn (1–3 từ) cho tới token tiếp theo
            nxt = wt[i + 1] if i + 1 < len(wt) else None
            if w in ("one's", "someone's") and s in _POSSESSIVE:
                i, j = i + 1, j + 1
                continue
            k = j
            while k < len(st) and k - j < 3 and (nxt is None or st[k] not in _forms(nxt)):
                k += 1
            if k == j:
                return False
            i, j = i + 1, k
            continue
        if s not in _forms(w) and not (w in _BE and s in _BE):
            return False
        i, j = i + 1, j + 1
    return i == len(wt) and j == len(st)


def _find(passage: str, surface: str) -> Optional[tuple[int, int]]:
    m = re.search(r"(?<![A-Za-z])" + r"\s+".join(map(re.escape, surface.split())) + r"(?![A-Za-z])",
                  passage, re.I)
    return (m.start(), m.end()) if m else None


def _check(passage: str, words: list, used: dict) -> tuple[dict, list]:
    """→ ({wordId: (start, end, surface)}, [từ thiếu])."""
    found, missing = {}, []
    for w in words:
        cand = [used.get(str(w["id"])) or "", w["word"]]
        hit = None
        for s in cand:
            s = re.sub(r"\s+", " ", str(s)).strip(" .,;:!?\"'")
            if s and _surface_ok(w["word"], s):
                pos = _find(passage, s)
                if pos and not any(a < pos[1] and pos[0] < b for a, b, _ in found.values()):
                    hit = (pos[0], pos[1], passage[pos[0]:pos[1]])
                    break
        if hit:
            found[w["id"]] = hit
        else:
            missing.append(w)
    return found, missing


def _prompt(words: list, genre: str, topic: str) -> str:
    lst = "\n".join(f'- id {w["id"]}: "{w["word"]}" ({w.get("pos") or ""}) = {w.get("vietnamese") or ""}' for w in words)
    return f"""Write {GENRES[genre][1]} about {topic}, 170-230 words, at B2-C1 level, for Vietnamese learners of IELTS.

It must naturally use EACH of these target words/phrases exactly once, with the meaning given:
{lst}

Rules:
- You may inflect a word (plural, past tense, -ing, third person); in a phrase only inflect the verb and replace
  placeholders such as "one's" / "sb" / "sth" with real words. Do not replace a target with a synonym.
- Each target must sit in a sentence whose context makes its meaning clear (a reader could guess it).
- The text must read like a real {GENRES[genre][0].lower()} — not a list of the words, not a vocabulary exercise.
- Do not put the target words in bold, quotes or brackets.

Return ONLY JSON:
{{"title": "short English title", "passage": "the text (use \\n between paragraphs)",
  "used": {{"<id>": "the exact form of that target as it appears in the passage"}},
  "vietnamese": "a natural Vietnamese translation of the whole text"}}"""


def generate(llm: LLM, words: list, recent_genres: Optional[list] = None) -> dict:
    """words: [{id, word, pos, vietnamese}] (4–8 từ). Trả {title, genre, genreId, topic, segments, vietnamese, wordIds}."""
    words = [w for w in words if str(w.get("word") or "").strip()][:8]
    if len(words) < 2:
        raise ValueError("Cần ít nhất 2 từ để viết đoạn văn.")
    recent = list(recent_genres or [])
    fresh = [g for g in GENRES if g not in recent[:4]] or list(GENRES)
    genre, topic = random.choice(fresh), random.choice(TOPICS)
    msgs = [{"role": "system", "content": "You are a skilled writer of English learning materials. Return ONLY valid JSON."},
            {"role": "user", "content": _prompt(words, genre, topic)}]
    data = llm.json(msgs, temperature=0.8, max_tokens=2200)
    passage = str(data.get("passage") or "").strip()
    used = data.get("used") if isinstance(data.get("used"), dict) else {}
    found, missing = _check(passage, words, used)
    if missing and passage:
        fix = llm.json(msgs + [
            {"role": "assistant", "content": __import__("json").dumps(data, ensure_ascii=False)},
            {"role": "user", "content": "These targets are missing or were replaced by other words: "
                                        + ", ".join(f'"{w["word"]}" (id {w["id"]})' for w in missing)
                                        + ". Revise the passage so EVERY target appears exactly once, keep everything else, "
                                          "and return the full corrected JSON."},
        ], temperature=0.4, max_tokens=2200)
        p2 = str(fix.get("passage") or "").strip()
        u2 = fix.get("used") if isinstance(fix.get("used"), dict) else {}
        f2, m2 = _check(p2, words, u2) if p2 else ({}, words)
        if len(f2) > len(found):
            data, passage, found = fix, p2, f2
    if len(found) < 2:
        raise ValueError("AI chưa viết được đoạn văn chứa các từ này, vui lòng thử lại.")

    segments, last = [], 0
    for wid, (a, b, surface) in sorted(found.items(), key=lambda kv: kv[1][0]):
        if a > last:
            segments.append({"text": passage[last:a]})
        segments.append({"text": surface, "wordId": wid})
        last = b
    if last < len(passage):
        segments.append({"text": passage[last:]})
    return {
        "title": str(data.get("title") or "").strip()[:100],
        "genreId": genre, "genre": GENRES[genre][0], "topic": topic,
        "segments": segments, "vietnamese": str(data.get("vietnamese") or "").strip(),
        "wordIds": [w["id"] for w in words if w["id"] in found],
        "words": [{k: w.get(k) for k in ("id", "word", "pos", "vietnamese")} for w in words if w["id"] in found],
        "wordCount": len(passage.split()),
    }
