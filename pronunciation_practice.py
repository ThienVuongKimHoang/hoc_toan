"""Luyện phát âm — 4 dạng bài, chấm theo âm vị bằng pron_engine (wav2vec2 nhận âm vị, tự host).

  pairs  — cặp âm dễ nhầm với người Việt (ship/sheep, think/sink…): nghe chọn từ + tự nói từng từ
  ending — âm cuối, đuôi -s / -ed: trắc nghiệm cách đọc đuôi + đọc cụm từ, câu (soi kỹ phụ âm cuối)
  stress — trọng âm từ học thuật nhiều âm tiết: bấm chọn âm tiết nhấn + nói (máy ước lượng)
  shadow — nhại câu: nghe câu mẫu, nói lại; chấm từng từ, từng âm, so tốc độ với câu mẫu

Lưu chung bảng speaking_sets / speaking_answers (mode = pairs|ending|stress|shadow). Audio mẫu giọng Mỹ
(chuẩn âm vị của espeak là en-us) lưu theo bộ như Speaking: q<id>.mp3 cho câu nói, q<1000+n>.mp3 cho bài nghe chọn.
Đáp án trắc nghiệm nằm trong data (client tự chấm) — đây là công cụ tự luyện, không phải bài thi.
"""
from __future__ import annotations

import asyncio
import random
import re
import uuid

import listening_practice as lp
import pron_engine as pe
import speaking_practice as sp

MODES = ("pairs", "ending", "stress", "shadow")
KINDS = {"pairs": "pr_word", "ending": "pr_end", "stress": "pr_stress", "shadow": "pr_shadow"}
KIND_MODE = {v: k for k, v in KINDS.items()}
VOICES = ["en-US-JennyNeural", "en-US-GuyNeural"]
QUIZ_BASE = 1000                       # id audio của bài nghe chọn / trắc nghiệm (không phải câu nói)
LIMIT = {"pr_word": 6, "pr_end": 12, "pr_stress": 6, "pr_shadow": 15}

# ─── Cặp âm dễ nhầm (chọn theo lỗi hay gặp của người Việt) ───────────────────
# key: (nhãn, âm A, âm B theo ký hiệu espeak, [(từ có âm A, từ có âm B)])
CONTRASTS = {
    "i_ii": ("/ɪ/ – /iː/", "ɪ", "iː", [("ship", "sheep"), ("sit", "seat"), ("hill", "heel"), ("fill", "feel"),
                                       ("hit", "heat"), ("bin", "bean"), ("chip", "cheap"), ("fit", "feet")]),
    "ae_e": ("/æ/ – /e/", "æ", "ɛ", [("bat", "bet"), ("man", "men"), ("bad", "bed"), ("sad", "said"),
                                      ("pan", "pen"), ("had", "head"), ("sat", "set"), ("track", "trek")]),
    "th_s": ("/θ/ – /s/", "θ", "s", [("think", "sink"), ("thick", "sick"), ("thing", "sing"), ("mouth", "mouse"),
                                      ("path", "pass"), ("faith", "face"), ("thumb", "sum"), ("worth", "worse")]),
    "th_t": ("/θ/ – /t/", "θ", "t", [("three", "tree"), ("thin", "tin"), ("thank", "tank"), ("both", "boat"),
                                      ("math", "mat"), ("thought", "taught"), ("theme", "team"), ("thorn", "torn")]),
    "dh_d": ("/ð/ – /d/", "ð", "d", [("they", "day"), ("then", "den"), ("those", "doze"), ("breathe", "breed"),
                                      ("though", "dough"), ("there", "dare"), ("worthy", "wordy")]),
    "sh_s": ("/ʃ/ – /s/", "ʃ", "s", [("she", "see"), ("ship", "sip"), ("shoe", "sue"), ("sheet", "seat"),
                                      ("shell", "sell"), ("shine", "sign"), ("mesh", "mess"), ("shock", "sock")]),
    "l_n": ("/l/ – /n/", "l", "n", [("light", "night"), ("low", "no"), ("lead", "need"), ("line", "nine"),
                                     ("lock", "knock"), ("lame", "name"), ("lap", "nap"), ("loan", "known")]),
    "r_l": ("/r/ – /l/", "ɹ", "l", [("rice", "lice"), ("right", "light"), ("road", "load"), ("rock", "lock"),
                                     ("grass", "glass"), ("fry", "fly"), ("pray", "play"), ("crime", "climb")]),
    "v_b": ("/v/ – /b/", "v", "b", [("very", "berry"), ("vote", "boat"), ("van", "ban"), ("vest", "best"),
                                     ("curve", "curb"), ("vet", "bet"), ("marvel", "marble"), ("vow", "bow")]),
    "v_w": ("/v/ – /w/", "v", "w", [("vest", "west"), ("vine", "wine"), ("vet", "wet"), ("verse", "worse"),
                                     ("veil", "whale"), ("vile", "while")]),
    "ch_sh": ("/tʃ/ – /ʃ/", "tʃ", "ʃ", [("chip", "ship"), ("cheap", "sheep"), ("chair", "share"), ("watch", "wash"),
                                         ("match", "mash"), ("cheer", "sheer"), ("chose", "shows"), ("catch", "cash")]),
    "u_uu": ("/ʊ/ – /uː/", "ʊ", "uː", [("full", "fool"), ("pull", "pool"), ("look", "Luke"), ("would", "wooed"),
                                        ("hood", "who'd"), ("soot", "suit")]),
    "uh_o": ("/ʌ/ – /ɑː/", "ʌ", "ɑː", [("cup", "cop"), ("luck", "lock"), ("nut", "not"), ("duck", "dock"),
                                        ("cut", "cot"), ("hut", "hot"), ("shut", "shot"), ("come", "calm")]),
    "s_z": ("/s/ – /z/ cuối từ", "s", "z", [("rice", "rise"), ("place", "plays"), ("bus", "buzz"), ("price", "prize"),
                                            ("face", "phase"), ("loose", "lose"), ("peace", "peas"), ("advice", "advise")]),
}
# âm → bài cặp âm nên luyện (cho "Âm bạn hay sai")
PHONE_CONTRAST = {"θ": "th_s", "ð": "dh_d", "ʃ": "sh_s", "tʃ": "ch_sh", "l": "l_n", "n": "l_n", "ɹ": "r_l",
                  "v": "v_b", "w": "v_w", "iː": "i_ii", "ɪ": "i_ii", "æ": "ae_e", "ɛ": "ae_e", "ʊ": "u_uu",
                  "uː": "u_uu", "ʌ": "uh_o", "ɑː": "uh_o", "z": "s_z", "s": "s_z"}


def _has(word: str, phone: str) -> bool:
    return any(p == phone for p, _ in pe.phonemes(word))


def contrasts() -> list:
    return [{"key": k, "label": v[0], "a": v[1], "b": v[2], "example": "/".join(v[3][0])} for k, v in CONTRASTS.items()]


# ─── Đuôi -s / -ed ───────────────────────────────────────────────────────────
ED_WORDS = ["worked", "asked", "watched", "helped", "laughed", "missed", "stopped", "finished", "looked", "fixed",
            "changed", "played", "lived", "called", "opened", "cleaned", "moved", "tried", "enjoyed", "travelled",
            "wanted", "needed", "decided", "started", "visited", "invited", "added", "ended", "created", "waited"]
S_WORDS = ["cats", "books", "stops", "likes", "helps", "writes", "months", "shops", "parents'",
           "dogs", "plays", "reads", "lives", "jobs", "friends", "calls", "cities", "goes",
           "watches", "changes", "classes", "houses", "pages", "boxes", "wishes", "uses", "places", "buses"]
END_PHRASES = ["I worked hard", "she asked questions", "we watched films", "he changed jobs", "they visited friends",
               "it helps a lot", "three months ago", "my parents' house", "she likes cats", "he needs books",
               "I finished it", "we played games", "it started raining", "she lives there", "the prices rose",
               "two weeks later", "he looked tired", "I missed the bus", "we decided to stay", "it costs less"]


def _ending(word: str) -> str | None:
    """Cách đọc đuôi theo espeak: 't','d','ɪd' (-ed) / 's','z','ɪz' (-s). None nếu không xác định được."""
    ph = [p for p, _ in pe.phonemes(word.rstrip("'"))]
    if len(ph) < 2:
        return None
    w = word.lower().rstrip("'")
    last, prev = ph[-1], ph[-2]
    if w.endswith("ed") and last in ("t", "d"):
        return "ɪd" if prev in ("ᵻ", "ɪ", "ə") else last
    if w.endswith("s") and last in ("s", "z"):
        return "ɪz" if prev in ("ᵻ", "ɪ", "ə") else last
    return None


# ─── Sinh bộ ────────────────────────────────────────────────────────────────

def _clean(s, n=400) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


def _gen_pairs(contrast: str) -> tuple:
    key = contrast if contrast in CONTRASTS else random.choice(list(CONTRASTS))
    label, pa, pb, pairs = CONTRASTS[key]
    pairs = [(a, b) for a, b in pairs if _has(a, pa) and _has(b, pb)]       # chỉ giữ cặp espeak xác nhận đúng âm
    qs = []
    for i, (a, b) in enumerate(pairs):
        qs.append({"kind": "pr_word", "text": a, "focus": [pa], "other": b, "pair": i, "side": "a"})
        qs.append({"kind": "pr_word", "text": b, "focus": [pb], "other": a, "pair": i, "side": "b"})
    quiz = [{"id": QUIZ_BASE + n, "pair": i, "say": random.choice("ab")}
            for n, i in enumerate(random.choices(range(len(pairs)), k=10))]
    meta = {"contrast": key, "label": label, "a": pa, "b": pb, "pairs": [list(p) for p in pairs], "quiz": quiz}
    return qs, meta, f"Cặp âm {label}"


def _gen_ending(llm, topic_hint: str) -> tuple:
    eds = [w for w in random.sample(ED_WORDS, 8) if _ending(w)][:5]
    ss = [w for w in random.sample(S_WORDS, 8) if _ending(w)][:5]
    quiz = []
    for n, w in enumerate(random.sample(eds + ss, len(eds + ss))):
        quiz.append({"id": QUIZ_BASE + n, "word": w, "type": "ed" if w.endswith("ed") else "s", "answer": _ending(w)})
    phrases = random.sample(END_PHRASES, 6)
    hint = f" Topic: {topic_hint}." if topic_hint else " Topics: work, study, travel, family, free time."
    data = llm.json([
        {"role": "system", "content": "You are an English pronunciation coach. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write 6 natural spoken sentences an IELTS Speaking candidate might say, 9-15 words each.{hint}
Each sentence must contain at least 3 words ending in -s/-es or -ed (plurals, 3rd person -s, past tense -ed),
ideally before a consonant (e.g. "worked there", "changes slowly") — this trains final consonants.
No numbers as digits, no quotation marks.
Return JSON: {{"sentences": ["..."]}}"""},
    ], temperature=0.8, max_tokens=900)
    sents = []
    for t in data.get("sentences") or []:
        t = _clean(t, 200)
        ws = pe.words_of(t)
        if 6 <= len(ws) <= 20 and sum(1 for w in ws if _ending(w)) >= 2:
            sents.append(t)
    qs = [{"kind": "pr_end", "text": p} for p in phrases] + [{"kind": "pr_end", "text": t} for t in sents[:6]]
    if len(qs) < 8:
        raise ValueError("AI sinh thiếu câu luyện âm cuối, vui lòng tạo lại.")
    return qs, {"quiz": quiz}, "Âm cuối, -s và -ed"


STRESS_SHIFT = [("economy", "economic"), ("photograph", "photography"), ("politics", "political"),
                ("analysis", "analytical"), ("democracy", "democratic"), ("technology", "technological"),
                ("family", "familiar"), ("history", "historical"), ("climate", "climatic"), ("energy", "energetic")]


def _gen_stress(llm, topic_hint: str) -> tuple:
    hint = f" Prefer words related to: {topic_hint}." if topic_hint else ""
    data = llm.json([
        {"role": "system", "content": "You are an English pronunciation coach. Return ONLY valid JSON."},
        {"role": "user", "content": f"""List 14 academic English words useful for IELTS (band 7-8), each with 3-5 syllables,
where Vietnamese learners often put the stress on the wrong syllable (e.g. "comfortable", "environment", "necessary").{hint}
Give each word split into spoken syllables with hyphens exactly as pronounced, e.g. "en-vi-ron-ment", "com-for-ta-ble".
Return JSON: {{"words": [{{"word": "...", "syllables": "a-b-c"}}]}}"""},
    ], temperature=0.7, max_tokens=900)
    items = [(_clean(x.get("word"), 30).lower(), _clean(x.get("syllables"), 60).lower())
             for x in data.get("words") or [] if isinstance(x, dict)]
    pair = random.choice(STRESS_SHIFT)
    qs, seen = [], set()
    for w, sy in [(pair[0], None), (pair[1], None)] + items:
        if not re.fullmatch(r"[a-z]+", w or "") or w in seen:
            continue
        syl = pe.syllables(w)
        if len(syl) < 2 or not any(s for _, s in syl):
            continue
        parts = [p for p in re.split(r"[-·\s]+", sy or "") if p]
        if len(parts) != len(syl) or "".join(parts) != w:
            parts = _hyphenate(w, len(syl))
            if not parts:
                continue
        stressed = next(i for i, (_, s) in enumerate(syl) if s)
        seen.add(w)
        qs.append({"kind": "pr_stress", "text": w, "syll": parts, "stress": stressed, "ipa": pe.ipa(w),
                   "shift": w in pair})
    if len(qs) < 8:
        raise ValueError("AI sinh thiếu từ luyện trọng âm, vui lòng tạo lại.")
    return qs[:12], {"shiftPair": list(pair)}, "Trọng âm từ"


_DIGRAPHS = ("tch", "ch", "sh", "th", "ph", "wh", "gh", "ck", "qu", "ng")
SYLL = {"economy": "e-con-o-my", "economic": "ec-o-nom-ic", "photograph": "pho-to-graph", "photography": "pho-tog-ra-phy",
        "politics": "pol-i-tics", "political": "po-lit-i-cal", "analysis": "a-nal-y-sis", "analytical": "an-a-lyt-i-cal",
        "democracy": "de-moc-ra-cy", "democratic": "dem-o-crat-ic", "technology": "tech-nol-o-gy",
        "technological": "tech-no-log-i-cal", "family": "fam-i-ly", "familiar": "fa-mil-iar", "history": "his-to-ry",
        "historical": "his-tor-i-cal", "climate": "cli-mate", "climatic": "cli-mat-ic", "energy": "en-er-gy",
        "energetic": "en-er-get-ic"}


def _hyphenate(word: str, n: int) -> list | None:
    """Tách chữ thành n âm tiết thô theo cụm nguyên âm (dự phòng khi AI tách sai); giữ nguyên ch/th/ph…"""
    if word in SYLL and len(SYLL[word].split("-")) == n:
        return SYLL[word].split("-")
    groups = [m.span() for m in re.finditer(r"[aeiouy]+", word)]
    if word.endswith("e") and len(groups) > n and groups[-1][0] == len(word) - 1:
        groups = groups[:-1]                                  # e câm cuối từ
    if len(groups) != n:
        return None
    cuts = [0]
    for (a0, a1), (b0, _) in zip(groups, groups[1:]):
        cons, units, i = word[a1:b0], [], 0
        while i < len(cons):                                  # chia cụm phụ âm thành "đơn vị", ch/th… là 1
            d = next((g for g in _DIGRAPHS if cons.startswith(g, i)), cons[i])
            units.append(d); i += len(d)
        k = len(units) // 2 if len(units) > 1 else 0          # 1 phụ âm → theo âm tiết sau; ≥2 → chia đôi
        cuts.append(a1 + sum(len(u) for u in units[:k]))
    cuts.append(len(word))
    return [word[cuts[i]:cuts[i + 1]] for i in range(n)]


def _gen_shadow(llm, topic_hint: str) -> tuple:
    theme = topic_hint or random.choice(sp.CUE_THEMES)
    data = llm.json([
        {"role": "system", "content": "You are an IELTS Speaking coach. Return ONLY valid JSON."},
        {"role": "user", "content": f"""Write 6 sentences a band 7-8 candidate might naturally SAY about "{theme}".
10-16 words each, spoken style (contractions, natural linking, phrases like "to be honest", "I'd say"),
varied structures, no numbers as digits, no quotation marks, no lists.
Return JSON: {{"sentences": ["..."]}}"""},
    ], temperature=0.8, max_tokens=900)
    sents = [t for t in (_clean(x, 200) for x in data.get("sentences") or []) if 7 <= len(pe.words_of(t)) <= 20]
    if len(sents) < 4:
        raise ValueError("AI sinh thiếu câu, vui lòng tạo lại.")
    return [{"kind": "pr_shadow", "text": t} for t in sents[:6]], {}, theme.capitalize()


async def _render(data: dict) -> None:
    sem = asyncio.Semaphore(5)
    d = sp.set_dir(data)
    d.mkdir(parents=True, exist_ok=True)
    voice = data["examiner"]
    gender = sp._GENDER.get(voice, "female")

    async def one(fid: int, text: str, rate: str):
        pcm = lp._silence(0.25)
        pcm.extend(await lp._speak(lp._say(text), voice, gender, rate, sem))
        pcm.extend(lp._silence(0.2))
        (d / f"q{fid}.mp3").write_bytes(lp._encode_mp3(pcm))
        return round(len(pcm) / lp.SAMPLE_RATE, 2)

    jobs, qmap = [], {}
    for q in data["questions"]:
        rate = "-5%" if q["kind"] in ("pr_shadow", "pr_end") else "-15%"
        jobs.append(one(q["id"], q["text"], rate)); qmap[len(jobs) - 1] = q
    for item in data.get("quiz") or []:
        if data["mode"] == "pairs":
            a, b = data["pairs"][item["pair"]]
            text = a if item["say"] == "a" else b
        else:
            text = item["word"].rstrip("'")
        jobs.append(one(item["id"], text, "-15%"))
    durs = await asyncio.gather(*jobs)
    for k, q in qmap.items():
        q["duration"] = durs[k]


def generate(llm, mode: str, contrast: str = "", topic_hint: str = "") -> dict:
    if not pe.available():
        raise ValueError("Server chưa cài bộ chấm phát âm.")
    mode = mode if mode in MODES else "pairs"
    topic_hint = _clean(topic_hint, 120)
    if mode == "pairs":
        qs, meta, theme = _gen_pairs(contrast)
    elif mode == "ending":
        qs, meta, theme = _gen_ending(llm, topic_hint)
    elif mode == "stress":
        qs, meta, theme = _gen_stress(llm, topic_hint)
    else:
        qs, meta, theme = _gen_shadow(llm, topic_hint)
    for i, q in enumerate(qs, 1):
        q["id"] = i
        q["part"] = 0
        q["limit"] = LIMIT[q["kind"]]
        if q["kind"] != "pr_stress":
            q["ipa"] = " ".join(pe.ipa(w, len(pe.words_of(q["text"])) > 1) for w in pe.words_of(q["text"]))
    data = {"mode": mode, "part": 0, "theme": theme, "topic": topic_hint, "examiner": random.choice(VOICES),
            "dir": uuid.uuid4().hex, "questions": qs, "model": getattr(llm, "last_model", None) if llm else None, **meta}
    asyncio.run(_render(data))
    return data


# ─── Chấm 1 lần nói ─────────────────────────────────────────────────────────

def evaluate(data: dict, q: dict, pcm) -> tuple:
    """→ (metrics, result). metrics = kết quả âm vị đầy đủ; result = tóm tắt để hiện lịch sử."""
    kind = q["kind"]
    r = pe.score(pcm, q["text"], focus=q.get("focus"), focus_final=kind == "pr_end")
    res = {"score": r["score"]}
    if kind == "pr_word":
        # âm đang luyện có đúng không, và máy có nghe thành âm của từ kia không
        target = [ph for ph in r["words"][0]["phones"] if ph["p"] in q["focus"]]
        other_phone = data["b"] if q.get("side") == "a" else data["a"]
        lvl = "bad" if any(t["lvl"] == "bad" for t in target) else "minor" if any(t["lvl"] == "minor" for t in target) else "ok"
        heard_other = any(pe.same(t.get("got") or "", other_phone) for t in target)
        res.update({"target": lvl, "heardOther": heard_other})
    elif kind == "pr_stress":
        st = (r["stress"] or [None])[0]
        if st:
            res.update({"stressGot": st["got"], "stressOk": st["got"] == q["stress"], "stressConfident": st["confident"]})
    elif kind == "pr_shadow":
        model_wpm = len(pe.words_of(q["text"])) / max(0.5, (q.get("duration") or 3) - 0.45) * 60
        you = len(pe.words_of(q["text"])) / max(0.5, r["seconds"] - 0.3) * 60
        res.update({"wpm": round(you), "modelWpm": round(model_wpm), "pace": round(you / model_wpm, 2)})
    bad = [i for i in r["issues"] if i["level"] == "bad"]
    res["errors"] = len(bad)
    return r, res


def error_stats(rows: list) -> list:
    """rows: list metrics (kết quả pe.score) → top âm hay sai: [{phone, count, words, contrast}]."""
    agg = {}
    for m in rows:
        for i in (m or {}).get("issues") or []:
            if i.get("level") != "bad":
                continue
            key = "final" if i.get("final") and not i.get("got") else i["phone"]
            a = agg.setdefault(key, {"phone": key, "count": 0, "words": [], "label": i["label"] if key == "final" else f"/{key}/",
                                     "tip": i.get("tip") or ""})
            a["count"] += 1
            if i.get("word") and i["word"].lower() not in a["words"] and len(a["words"]) < 5:
                a["words"].append(i["word"].lower())
    out = sorted(agg.values(), key=lambda x: -x["count"])[:5]
    for a in out:
        if a["phone"] == "final":
            a["label"] = "Nuốt âm cuối"
            a["mode"] = "ending"
        else:
            a["contrast"] = PHONE_CONTRAST.get(a["phone"])
    return out
