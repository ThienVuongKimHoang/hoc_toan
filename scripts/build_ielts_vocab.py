#!/usr/bin/env python3
"""Dựng lại bộ từ vựng IELTS cho trang "Ôn luyện IELTS" → frontend/src/data/vocabulary.js

Nguồn danh sách từ (chỉ lấy HEADWORD, mọi nghĩa/ví dụ/collocation do AI tự sinh):
  - scripts/data/awl.json        Academic Word List (Coxhead, 2000) — 570 họ từ, 10 sublist
  - scripts/data/nawl_stats.csv  New Academic Word List 1.2 (Browne, Culligan & Phillips),
                                 CC BY-SA 4.0 — newgeneralservicelist.com
  - Từ/cụm chủ đề IELTS band 7+  AI sinh theo TOPICS bên dưới

Các bước:
  1. 635 từ cũ ("Nền tảng"): sửa lỗi dính chữ do trích từ PDF ở example/vietnamese.
     AI CHỈ được thêm/bớt dấu cách — kiểm tra bằng cách bỏ hết khoảng trắng phải ra
     đúng chuỗi cũ, không qua thì giữ bản cũ.
  2. Sinh danh sách từ chủ đề IELTS.
  3. Sinh pos / nghĩa tiếng Việt / câu ví dụ / collocations / họ từ / level cho mọi từ mới.
  4. IPA bằng eng_to_ipa (pip install eng-to-ipa — không phải dependency của app).

id của 635 từ cũ giữ nguyên (vocab_progress trong DB tham chiếu theo id); từ mới
đánh số tiếp từ 636 theo thứ tự cố định (AWL → NAWL → chủ đề).

Chạy (cần WRITING_LLM_* trong .env — model Qwen trên GPU):
    python3 scripts/build_ielts_vocab.py
Kết quả AI được cache ở scripts/data/vocab_cache.json (không commit) để chạy lại
không phải gọi lại — xoá file đó nếu muốn sinh lại từ đầu.
"""
from __future__ import annotations

import csv
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import eng_to_ipa

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import writing_practice  # noqa: E402  (LLM: GPU, không có Groq fallback ở script)

DATA = ROOT / "scripts" / "data"
DEST = ROOT / "frontend" / "src" / "data" / "vocabulary.js"
CACHE = DATA / "vocab_cache.json"
WORKERS = 4

OLD_CATEGORY_LABELS = {
    "accidents": "Tai nạn", "appearance": "Ngoại hình", "communication": "Giao tiếp",
    "countryside": "Nông thôn", "culture": "Văn hóa & Tôn giáo", "education": "Giáo dục",
    "entertainment": "Giải trí & Truyền thông", "environment": "Môi trường & Thiên nhiên",
    "family": "Gia đình & Các mối quan hệ", "food": "Ẩm thực", "health": "Sức khỏe",
}

TOPICS = [  # id, tiếng Việt, mô tả cho AI
    ("technology", "Công nghệ", "technology, the internet, AI and automation"),
    ("work", "Công việc & Nghề nghiệp", "work, employment, careers and the workplace"),
    ("crime", "Tội phạm & Pháp luật", "crime, punishment, law and justice"),
    ("government", "Chính phủ & Xã hội", "government, public spending, policy and society"),
    ("economy", "Kinh tế & Toàn cầu hoá", "economy, globalisation, trade and business"),
    ("urban", "Đô thị hoá & Nhà ở", "urbanisation, cities, housing and infrastructure"),
    ("transport", "Giao thông", "transport, traffic congestion and commuting"),
    ("tourism", "Du lịch", "tourism and international travel"),
    ("science", "Khoa học & Nghiên cứu", "science, research and space exploration"),
    ("media", "Truyền thông & Quảng cáo", "media, news, advertising and social media"),
    ("ielts-health", "Sức khoẻ cộng đồng", "public health, healthcare systems, diet and lifestyle"),
    ("ielts-environment", "Môi trường & Biến đổi khí hậu", "climate change, pollution, conservation and energy"),
    ("ielts-education", "Giáo dục học thuật", "education systems, universities and learning"),
    ("culture-ielts", "Văn hoá & Toàn cầu", "culture, tradition, language and globalisation"),
]
TOPIC_SIZE = 40
# Kho chỉ giữ từ band 7–8 trở lên (C1–C2); từ A2–B2 bị bỏ. Chủ đề và cụm từ được sinh
# thêm cho tới khi mỗi mục đủ số từ C1–C2 dưới đây.
KEEP_LEVELS = {"C1", "C2"}
TOPIC_TARGET = 70
TOP_UP_ROUNDS = 3


def review_natural(cache: dict, items: list) -> None:
    """AI đóng vai giám khảo bản xứ duyệt độ tự nhiên. items: [(key, text, purpose)].
    Lý do: bị ép 'khó hơn', AI hay bịa cụm gượng ('a moving goalpost, really',
    'the recalibration of travel paradigms') — dùng trong bài thi còn bị trừ điểm."""
    rv = cache.setdefault("review", {})
    todo = [it for it in items if it[0] not in rv]

    def do(batch):
        data = llm_json(
            "You are a strict native-speaker IELTS examiner. Rate each item 1-5 for how NATURAL and USEFUL it is:\n"
            "5 = very natural, widely used by educated native speakers, fits the purpose perfectly;\n"
            "4 = natural and fits, slightly less common;\n"
            "3 = understandable but a bit odd, forced, wordy or not quite the right job;\n"
            "2 = unnatural collocation, pretentious, word-salad or made-up idiom;\n"
            "1 = wrong or meaningless.\n"
            "Be harsh with rare words stacked together, odd adverbs (e.g. 'oscillated irregularly'), filler tags "
            "('..., honestly', '..., really') and phrases that do not do the stated job.\n"
            'Return JSON: {"results": [{"id": 0, "score": 4}]}\n\n'
            + json.dumps([{"id": i, "item": t, "purpose": pu} for i, (_k, t, pu) in enumerate(batch)], ensure_ascii=False),
            max_tokens=1500, temperature=0)
        res = {}
        for x in data.get("results") or []:
            try:
                res[int(x.get("id"))] = int(x.get("score")) >= 4
            except (TypeError, ValueError):
                pass
        with _lock:
            for i, (k, _t, _pu) in enumerate(batch):
                if i in res:
                    rv[k] = res[i]
        save_cache(cache)

    if todo:
        run_batches(todo, 25, do, "duyệt tự nhiên")

PHRASE_SETS = [  # id, tiếng Việt, kỹ năng, mô tả cho AI
    ("ph-t1-intro", "Task 1 · Mở bài & Overview", "writing",
     "IELTS Writing Task 1: paraphrasing the task in the introduction and writing the overview (main features)"),
    ("ph-t1-trend", "Task 1 · Mô tả xu hướng", "writing",
     "IELTS Writing Task 1: describing trends over time — rises, falls, fluctuations, peaks, stability, speed and size of change"),
    ("ph-t1-compare", "Task 1 · So sánh & tỉ lệ", "writing",
     "IELTS Writing Task 1: comparing figures, proportions and rankings (fractions, percentages, largest/smallest share)"),
    ("ph-t1-process", "Task 1 · Quy trình & bản đồ", "writing",
     "IELTS Writing Task 1: describing a process (stages, sequence, passive forms) and changes on maps"),
    ("ph-t2-opinion", "Task 2 · Nêu quan điểm", "writing",
     "IELTS Writing Task 2: stating and strengthening an opinion, agreeing/disagreeing, writing the thesis"),
    ("ph-t2-argue", "Task 2 · Lập luận, nhượng bộ & nói giảm", "writing",
     "IELTS Writing Task 2: developing arguments, conceding the other side, hedging and qualifying claims"),
    ("ph-t2-cause", "Task 2 · Nguyên nhân, hệ quả & giải pháp", "writing",
     "IELTS Writing Task 2: explaining causes, effects, problems and proposing solutions"),
    ("ph-t2-link", "Task 2 · Liên kết, ví dụ & kết luận", "writing",
     "IELTS Writing Task 2: linking ideas, adding and contrasting, giving examples, concluding"),
    ("ph-sp-time", "Speaking · Mua thời gian & câu đệm", "speaking",
     "IELTS Speaking: natural ways to buy time, react to a question, self-correct and fill pauses"),
    ("ph-sp-opinion", "Speaking · Nêu ý kiến tự nhiên", "speaking",
     "IELTS Speaking: giving personal opinions, preferences and feelings naturally in conversation"),
    ("ph-sp-idiom", "Speaking · Thành ngữ thông dụng", "speaking",
     "IELTS Speaking: common, natural English idioms and informal expressions that native speakers really use (not outdated ones)"),
    ("ph-sp-part2", "Speaking · Kể chuyện Part 2", "speaking",
     "IELTS Speaking Part 2: telling a story, describing a person/place/experience, sequencing and reflecting"),
    ("ph-sp-part3", "Speaking · Suy đoán & khái quát Part 3", "speaking",
     "IELTS Speaking Part 3: generalising, speculating about the future, comparing past and present, giving balanced views"),
]
PHRASE_SIZE = 30
SKILL_LABEL = {"writing": "Writing", "speaking": "Speaking"}
# Sửa/bỏ từ chủ đề AI sinh sai (phát hiện khi rà mẫu)
TOPIC_RENAME = {"renumerate": "remunerate"}
TOPIC_DROP = {"sedentary indolence"}
# Qwen thỉnh thoảng lẫn chữ Trung/Nhật/Hàn/Nga vào nghĩa tiếng Việt → loại, sinh lại
FOREIGN_SCRIPT = re.compile(r"[\u0400-\u04ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")

# Các mục AI không sửa được vì bản gốc có lỗi chính tả thật (sửa luôn chữ thì trượt kiểm tra
# "chỉ được thêm/bớt dấu cách") — sửa tay, ghi đè sau bước AI.
MANUAL_FIXES = {
    1:   {"example": "As I turned around, I accidentally hit him in the face"},
    113: {"example": "Scotland is famous for its spectacular scenery.", "vietnamese": "Hùng vĩ, ngoạn mục"},
    150: {"example": "On the island the people worshipped different gods."},
    160: {"example": "The process of adaptation to a new school is difficult for some children",
          "vietnamese": "Sự thích nghi, thích ứng"},
    164: {"example": "The teacher drew an analogy between the human heart and a pump"},
    179: {"example": "Is there a French word that is the exact equivalent of the English word ‘home’?"},
    195: {"example": "Teachers have a limited amount of time to interact with each child"},
    204: {"example": "The schools need to assess children’s mathematical ability"},
    255: {"example": "The book gives potted biographies of all the major painters"},
    263: {"example": "Moonlight Sonata was one of Beethoven’s finest compositions"},
    269: {"example": "The band’s debut album was a huge success"},
    274: {"example": "The media dubbed anorexia ‘the slimming disease’"},
    305: {"vietnamese": "Lừa dối, gây lạc hướng"},
    318: {"example": "‘The Big Bang Theory’ was the network show with the highest rating."},
    396: {"example": "The police are all over town. He’s caught, like a rat in a trap."},
    451: {"vietnamese": "Quý giá, cầu kì, đẹp tuyệt"},
    459: {"vietnamese": "Lác đác; lưa thưa; rải rác"},
    467: {"vietnamese": "Sự ngon miệng, thèm ăn"},
    474: {"vietnamese": "Rượu cốc tai"},
}
NAWL_PARTS = 5


# ─── Tiện ích ────────────────────────────────────────────────────────────────

def extract_array(text: str, name: str):
    m = re.search(r"export const %s = (\[.*?\]);" % name, text, re.S)
    if not m:
        raise ValueError(f"Không thấy export `{name}`")
    return json.loads(m.group(1))


_lock = threading.Lock()


def load_cache() -> dict:
    return json.loads(CACHE.read_text("utf-8")) if CACHE.exists() else {}


def save_cache(cache: dict) -> None:
    with _lock:
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=0), "utf-8")


def nospace(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def to_ipa(word: str) -> str:
    out = eng_to_ipa.convert(word)
    return "" if "*" in out else out


def llm_json(prompt: str, max_tokens: int = 4000, temperature: float = 0.3) -> dict:
    llm = writing_practice.LLM()
    return llm.json([
        {"role": "system", "content": "You are an expert IELTS teacher and lexicographer for Vietnamese learners. Return ONLY valid JSON."},
        {"role": "user", "content": prompt},
    ], temperature=temperature, max_tokens=max_tokens)


def run_batches(items, size, fn, label):
    batches = [items[i:i + size] for i in range(0, len(items), size)]
    done = [0]

    def wrap(b):
        try:
            fn(b)
        except Exception as e:  # một lô lỗi không làm hỏng cả lần chạy — chạy lại sẽ bù
            print(f"  ! {label}: lô lỗi ({e})", flush=True)
        with _lock:
            done[0] += 1
            if done[0] % 5 == 0 or done[0] == len(batches):
                print(f"  {label}: {done[0]}/{len(batches)} lô", flush=True)

    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(wrap, batches))


# ─── 1. Sửa dính chữ ─────────────────────────────────────────────────────────

def needs_fix(s: str) -> bool:
    toks = re.findall(r"[A-Za-zÀ-ỹ]+", s or "")
    return any(len(t) >= 12 for t in toks) or bool(re.search(r"[a-zà-ỹ][A-ZÀ-Ỹ]|[,.;:][^\s\d,.;:)\"']", s or ""))


def fix_spacing(old: list, cache: dict) -> None:
    fixes = cache.setdefault("spacing", {})

    def pending(w):
        f = fixes.get(str(w["id"]))
        if f is None:
            return True
        return any(not f.get(k) and needs_fix(w[k]) for k in ("example", "vietnamese"))

    def do(batch):
        payload = [{"id": w["id"], "example": w["example"], "vietnamese": w["vietnamese"]} for w in batch]
        data = llm_json(
            "These dictionary entries were extracted from a PDF and many spaces between words were lost "
            "(e.g. 'Asi turnedaround,Iaccidentallyhit him' → 'As I turned around, I accidentally hit him'; "
            "'Một cáchtìnhcờ' → 'Một cách tình cờ').\n"
            "Restore the correct spacing in \"example\" (English) and \"vietnamese\". RULES: you may ONLY insert or "
            "remove spaces. Do NOT change, add, remove or reorder any letter or punctuation mark, do not fix "
            "spelling or capitalisation. If a field is already correct, return it unchanged.\n"
            'Return JSON: {"items": [{"id": ..., "example": "...", "vietnamese": "..."}]}\n\n'
            + json.dumps(payload, ensure_ascii=False),
            temperature=0.0)
        by_id = {str(x.get("id")): x for x in data.get("items") or [] if isinstance(x, dict)}
        for w in batch:
            got = by_id.get(str(w["id"])) or {}
            with _lock:
                res = dict(fixes.get(str(w["id"])) or {})
                for f in ("example", "vietnamese"):
                    new = re.sub(r"\s+", " ", str(got.get(f) or "")).strip()
                    if new and nospace(new) == nospace(w[f]):
                        res[f] = new
                    else:
                        res.setdefault(f, None)
                fixes[str(w["id"])] = res
        save_cache(cache)

    for size in (25, 6, 1):  # lô nhỏ dần: lô lớn hay bị AI "tiện tay" sửa chính tả → trượt kiểm tra
        todo = [w for w in old if pending(w)]
        if not todo:
            break
        print(f"  lô {size}: {len(todo)} mục", flush=True)
        run_batches(todo, size, do, "sửa dính chữ")


# ─── 2. Danh sách từ chủ đề ──────────────────────────────────────────────────

def topic_words(cache: dict, existing: set) -> dict:
    topics = cache.setdefault("topics", {})
    todo = [t for t in TOPICS if t[0] not in topics]

    def do(batch):
        for tid, _vi, desc in batch:
            data = llm_json(
                f"List {TOPIC_SIZE + 10} advanced (C1-C2, IELTS band 7-9) English words and short collocations/phrases "
                f"that high-scoring candidates use in IELTS Writing Task 2 and Speaking Part 3 on the topic: {desc}.\n"
                "Mix single words (verbs, nouns, adjectives) and 2-4 word collocations (e.g. 'exacerbate', "
                "'curb emissions', 'a double-edged sword'). Avoid basic words a B1 learner knows (e.g. 'computer', 'job').\n"
                'Return JSON: {"words": ["...", "..."]}',
                max_tokens=1500, temperature=0.5)
            words = [re.sub(r"\s+", " ", str(x)).strip() for x in data.get("words") or []]
            words = [TOPIC_RENAME.get(x.lower(), x) for x in words if x.lower() not in TOPIC_DROP]
            with _lock:
                topics[tid] = [x for x in words if 2 <= len(x) <= 40]
        save_cache(cache)

    run_batches(todo, 1, do, "từ chủ đề")
    out, seen = {}, set(existing)
    for tid, _vi, _d in TOPICS:
        lst = []
        for x in topics.get(tid, []):
            if x.lower() in TOPIC_DROP:
                continue
            x = TOPIC_RENAME.get(x.lower(), x)
            k = x.lower()
            if k not in seen:
                seen.add(k)
                lst.append(x)
        out[tid] = lst
    return out


def top_up(label, sets, lists_key, cache, existing, good_count, ask, enrich_fn, target):
    """Sinh thêm mục cho các nhóm còn thiếu từ C1–C2. sets: [(id, desc)];
    good_count(id) → số mục C1–C2 đang có; ask(id, desc, have) → list mục mới."""
    lists = cache[lists_key]
    for rnd in range(TOP_UP_ROUNDS):
        short = [(i, d) for i, d in sets if good_count(i) < target]
        if not short:
            return
        print(f"  {label} vòng {rnd + 1}: {len(short)} mục còn thiếu", flush=True)

        def do(batch):
            for i, d in batch:
                have = lists.get(i, [])
                new = ask(i, d, have)
                with _lock:
                    seen = {x.lower() for x in lists.get(i, [])} | existing
                    lists[i] = lists.get(i, []) + [x for x in new if x.lower() not in seen]
            save_cache(cache)

        run_batches(short, 1, do, f"thêm {label}")
        enrich_fn()


# ─── 3. Sinh nội dung cho từ mới ─────────────────────────────────────────────

def example_ok(entry: dict, word: str) -> bool:
    ex = (entry.get("example") or "").lower()
    if not ex:
        return False
    forms = {word.lower(), *[f.lower() for f in entry.get("family") or []]}
    if any(re.search(r"\b" + re.escape(f) + r"\b", ex) for f in forms if f):
        return True
    # cụm từ / từ chia thì: chấp nhận khi mọi từ nội dung (≥4 chữ) xuất hiện dưới dạng gốc
    keys = [k[: max(4, len(k) - 2)] for k in re.findall(r"[a-z]+", word.lower()) if len(k) >= 4]
    return bool(keys) and all(k in ex for k in keys)


def enrich(words: list, cache: dict) -> None:
    store = cache.setdefault("entries", {})
    todo = [w for w in words if w["word"].lower() not in store]

    def do(batch):
        payload = [{"word": w["word"], **({"family": w["family"][:8]} if w.get("family") else {})} for w in batch]
        data = llm_json(
            "For each English headword below, write a learner's dictionary entry for Vietnamese IELTS students.\n"
            "- \"pos\": main part of speech abbreviation (n., v., adj., adv., phr., …)\n"
            "- \"vietnamese\": concise, accurate Vietnamese meaning(s) in the academic sense (max ~12 words)\n"
            "- \"example\": ONE natural academic sentence (IELTS Writing/Reading style, 12-25 words) that USES the headword "
            "(or an inflected form of it)\n"
            "- \"collocations\": 2-4 common academic collocations with the word\n"
            "- \"family\": 2-5 other members of its word family (empty array for phrases)\n"
            "- \"level\": CEFR level of the headword: B1, B2, C1 or C2\n"
            'Return JSON: {"items": [{"word": "...", "pos": "...", "vietnamese": "...", "example": "...", '
            '"collocations": ["..."], "family": ["..."], "level": "C1"}]}\n\n'
            + json.dumps(payload, ensure_ascii=False),
            max_tokens=4500, temperature=0.3)
        by_word = {str(x.get("word") or "").lower(): x for x in data.get("items") or [] if isinstance(x, dict)}
        for w in batch:
            e = by_word.get(w["word"].lower())
            if (not e or not e.get("vietnamese") or not example_ok(e, w["word"])
                    or FOREIGN_SCRIPT.search(json.dumps(e, ensure_ascii=False))):
                continue  # để lần chạy sau (hoặc vòng thử lại) sinh lại
            entry = {
                "pos": str(e.get("pos") or "").strip(),
                "vietnamese": re.sub(r"\s+", " ", str(e["vietnamese"])).strip(),
                "example": re.sub(r"\s+", " ", str(e["example"])).strip(),
                "collocations": [str(c).strip() for c in (e.get("collocations") or []) if str(c).strip()][:4],
                "family": [str(c).strip() for c in (e.get("family") or []) if str(c).strip()][:6],
                "level": e.get("level") if e.get("level") in ("B1", "B2", "C1", "C2") else "C1",
            }
            with _lock:
                store[w["word"].lower()] = entry
        save_cache(cache)

    for rnd in range(3):  # vòng sau chỉ chạy lại những từ chưa đạt kiểm tra
        todo = [w for w in words if w["word"].lower() not in store]
        if not todo:
            break
        print(f"  vòng {rnd + 1}: {len(todo)} từ cần sinh", flush=True)
        run_batches(todo, 12, do, "sinh nội dung")


# ─── 3b. Cụm từ Writing & Speaking ──────────────────────────────────────────

def phrase_list(cache: dict, existing: set) -> dict:
    lists = cache.setdefault("phrases", {})
    todo = [t for t in PHRASE_SETS if t[0] not in lists]

    def do(batch):
        for pid, _vi, skill, desc in batch:
            style = ("formal written academic English" if skill == "writing"
                     else "natural spoken English (fluent, informal but appropriate for an exam)")
            data = llm_json(
                f"List {PHRASE_SIZE + 10} useful English phrases (2-7 words) for this purpose: {desc}.\n"
                f"Register: {style}. Level: what band 6.5-8 candidates use; mix common and more advanced ones.\n"
                "Rules: complete, ready-to-use phrases (e.g. 'rose steadily to', 'it could be argued that', "
                "'off the top of my head'); NO placeholders like sb/sth/X/...; no single words; "
                "no over-used clichés that examiners dislike (e.g. 'in a nutshell', 'last but not least', "
                "'every coin has two sides', 'raining cats and dogs').\n"
                'Return JSON: {"phrases": ["...", "..."]}',
                max_tokens=1500, temperature=0.5)
            items = [re.sub(r"\s+", " ", str(x)).strip(" .,;") for x in data.get("phrases") or []]
            items = [x for x in items if 2 <= len(x.split()) <= 8 and not re.search(r"\b(sb|sth|X)\b|\.\.\.|…|/", x)]
            with _lock:
                lists[pid] = items
        save_cache(cache)

    run_batches(todo, 1, do, "cụm từ")
    out, seen = {}, set(existing)
    for pid, *_ in PHRASE_SETS:
        lst = []
        for x in map(_lower_first, lists.get(pid, [])):
            if TAIL_TAG.search(x):
                continue
            if x.lower() not in seen:
                seen.add(x.lower())
                lst.append(x)
        out[pid] = lst
    return out


def _apos(s: str) -> str:
    return (s or "").lower().replace("’", "'")


def phrase_example_ok(entry: dict, phrase: str) -> bool:
    """Câu ví dụ phải chứa NGUYÊN cụm (bài Điền từ đục lỗ đúng cụm này)."""
    return _apos(phrase) in _apos(entry.get("example"))


# Đuôi gượng AI hay gắn vào cụm nói ("..., honestly", "... if ever") — bỏ cả cụm
TAIL_TAG = re.compile(r"(,\s*(honestly|really|retrospectively|all things considered|if I'm honest|to be honest)|\bif ever)\s*$", re.I)


def _lower_first(x: str) -> str:
    """'Generally speaking' → 'generally speaking'; giữ 'I', "I'm", "I'd"…"""
    first = x.split(" ", 1)[0]
    return x if re.match(r"^I($|')", first) else x[:1].lower() + x[1:]


def enrich_phrases(phrases: dict, cache: dict) -> None:
    store = cache.setdefault("phrase_entries", {})
    for k in [k for k, e in store.items() if not phrase_example_ok(e, k.split("|", 1)[1])]:
        del store[k]  # mục cũ không đạt kiểm tra mới → sinh lại
    meta = {pid: (skill, desc) for pid, _vi, skill, desc in PHRASE_SETS}

    def do(batch):
        pid = batch[0][0]
        skill, desc = meta[pid]
        data = llm_json(
            f"For each English phrase below (used for: {desc}), write a learner's entry for Vietnamese IELTS students.\n"
            "- \"vietnamese\": concise, accurate Vietnamese meaning (max ~12 words)\n"
            f"- \"example\": ONE natural example {'sentence from a high-scoring IELTS essay/report' if skill == 'writing' else 'answer an IELTS Speaking candidate might say'} "
            "(12-30 words) containing the phrase EXACTLY as written, word for word and uninterrupted (do not insert words inside it or change its tense)\n"
            "- \"note\": VIETNAMESE, 1-2 sentences: when/how to use it, its register (trang trọng/thân mật), "
            "and a common mistake or what to avoid (e.g. idioms are for Speaking, not Writing)\n"
            "- \"alternatives\": 1-3 similar phrases with the same function\n"
            "- \"level\": CEFR level of the phrase: B1, B2, C1 or C2\n"
            'Return JSON: {"items": [{"phrase": "...", "vietnamese": "...", "example": "...", "note": "...", '
            '"alternatives": ["..."], "level": "B2"}]}\n\n'
            + json.dumps([x for _p, x in batch], ensure_ascii=False),
            max_tokens=4500, temperature=0.3)
        by = {str(x.get("phrase") or "").lower().strip(" .,;"): x for x in data.get("items") or [] if isinstance(x, dict)}
        for _p, x in batch:
            e = by.get(x.lower())
            if (not e or not e.get("vietnamese") or not e.get("note") or not phrase_example_ok(e, x)
                    or FOREIGN_SCRIPT.search(json.dumps(e, ensure_ascii=False))):
                continue
            with _lock:
                store[f"{pid}|{x.lower()}"] = {
                    "pos": "phr.",
                    "vietnamese": re.sub(r"\s+", " ", str(e["vietnamese"])).strip(),
                    "example": re.sub(r"\s+", " ", str(e["example"])).strip(),
                    "note": re.sub(r"\s+", " ", str(e["note"])).strip(),
                    "collocations": [str(c).strip() for c in (e.get("alternatives") or []) if str(c).strip()][:3],
                    "family": [],
                    "level": e.get("level") if e.get("level") in ("B1", "B2", "C1", "C2") else "B2",
                }
        save_cache(cache)

    for rnd in range(3):
        todo = [(pid, x) for pid, lst in phrases.items() for x in lst if f"{pid}|{x.lower()}" not in store]
        if not todo:
            break
        print(f"  vòng {rnd + 1}: {len(todo)} cụm cần sinh", flush=True)
        # lô theo từng mục (cùng ngữ cảnh), 10 cụm/lô
        batches = []
        for pid in phrases:
            items = [t for t in todo if t[0] == pid]
            batches += [items[i:i + 10] for i in range(0, len(items), 10)]
        run_batches(batches, 1, lambda b: do(b[0]), "nội dung cụm từ")


# ─── 4. Cấp độ cho bộ "Nền tảng" ────────────────────────────────────────────

LEVELS = ("A2", "B1", "B2", "C1", "C2")


def basic_levels(old: list, cache: dict) -> None:
    """Bộ 635 từ cũ không có level — nhờ AI xếp CEFR để lọc được theo band."""
    store = cache.setdefault("basic_level", {})

    def do(batch):
        data = llm_json(
            "Assign the CEFR level (A2, B1, B2, C1 or C2) of each English word/phrase below, in the sense given "
            "(Vietnamese meaning). Judge like the English Vocabulary Profile: how advanced a learner must be to use it.\n"
            'Return JSON: {"items": [{"id": 1, "level": "B1"}]}\n\n'
            + json.dumps([{"id": w["id"], "word": w["word"], "meaning": w["vietnamese"]} for w in batch], ensure_ascii=False),
            max_tokens=1500, temperature=0)
        with _lock:
            for x in data.get("items") or []:
                if isinstance(x, dict) and x.get("level") in LEVELS:
                    store[str(x.get("id"))] = x["level"]
        save_cache(cache)

    for _ in range(3):
        todo = [w for w in old if str(w["id"]) not in store]
        if not todo:
            break
        run_batches(todo, 40, do, "xếp cấp độ")


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    cache = load_cache()
    for k, e in list(cache.get("entries", {}).items()):
        if FOREIGN_SCRIPT.search(json.dumps(e, ensure_ascii=False)):
            del cache["entries"][k]
    src_text = DEST.read_text("utf-8")
    prev_all = extract_array(src_text, "vocabulary")
    # id lớn nhất từng cấp: từ đã xoá không bao giờ trả id lại (tiến độ cũ không gắn nhầm từ mới)
    m = re.search(r"export const maxIssuedId = (\d+);", src_text)
    max_issued = max([int(m.group(1)) if m else 0, *[w["id"] for w in prev_all]])
    old = [w for w in prev_all if w["id"] <= 635]

    print("1) Sửa dính chữ cho 635 từ cũ…", flush=True)
    fix_spacing(old, cache)
    fixes = cache["spacing"]
    unfixed = []
    for w in old:
        f = fixes.get(str(w["id"])) or {}
        for field in ("example", "vietnamese"):
            if f.get(field):
                w[field] = f[field]
            elif needs_fix(w[field]) and field not in MANUAL_FIXES.get(w["id"], {}):
                unfixed.append((w["id"], field, w[field]))
        w.update(MANUAL_FIXES.get(w["id"], {}))
        w["source"] = "basic"
    print(f"   còn {len(unfixed)} trường nghi dính chữ không sửa được (giữ nguyên)")

    print("1b) Xếp cấp độ CEFR cho bộ Nền tảng…", flush=True)
    basic_levels(old, cache)
    for w in old:
        w["level"] = w.get("level") or cache["basic_level"].get(str(w["id"]), "B1")

    existing = {w["word"].lower() for w in old}

    awl = json.loads((DATA / "awl.json").read_text("utf-8"))
    # AWL giữ đủ 570 họ từ dù trùng bộ "Nền tảng" (học theo sublist cần đủ từ);
    # NAWL và từ chủ đề mới bỏ trùng với cả hai.
    awl_words = list(awl)
    existing |= {a["word"].lower() for a in awl_words}

    nawl_rows = sorted(csv.DictReader((DATA / "nawl_stats.csv").open(encoding="utf-8-sig")), key=lambda r: int(r["Rank"]))
    nawl_words = []
    for r in nawl_rows:
        w = r["Word"].strip()
        if w.lower() not in existing:
            existing.add(w.lower())
            nawl_words.append({"word": w, "rank": int(r["Rank"])})

    print("2) Danh sách từ chủ đề IELTS…", flush=True)
    topics = topic_words(cache, existing)

    all_new = ([{"word": a["word"], "family": a["family"]} for a in awl_words]
               + [{"word": n["word"]} for n in nawl_words]
               + [{"word": x} for tid in topics for x in topics[tid]])
    print(f"3) Sinh nội dung cho {len(all_new)} từ mới…", flush=True)
    enrich(all_new, cache)
    store = cache["entries"]
    lvl = lambda w: (store.get(w.lower()) or {}).get("level")
    tdesc = {t: d for t, _v, d in TOPICS}
    tok = lambda tid, x: lvl(x) in KEEP_LEVELS and cache.get("review", {}).get(f"{tid}|{x.lower()}") is True

    def review_topics():
        review_natural(cache, [(f"{t}|{x.lower()}", x, f"advanced vocabulary for IELTS Writing Task 2 / Speaking Part 3 on: {tdesc[t]}")
                               for t in topics for x in topics[t] if lvl(x) in KEEP_LEVELS])

    def ask_topic(tid, desc, have):
        data = llm_json(
            f"List 45 MORE advanced English words and short collocations (C1-C2 only, what band 8-9 candidates use) "
            f"for IELTS Writing Task 2 / Speaking Part 3 on the topic: {desc}.\n"
            "Only genuinely advanced, less common items (e.g. 'exacerbate', 'stringent regulations', 'erode public trust'); "
            "NO B1-B2 words such as 'pollution', 'improve', 'important'. Do not repeat any of these: "
            + json.dumps(have[-160:], ensure_ascii=False) + '\nReturn JSON: {"words": ["..."]}',
            max_tokens=1500, temperature=0.6)
        out = [re.sub(r"\s+", " ", str(x)).strip() for x in data.get("words") or []]
        return [x for x in out if 2 <= len(x) <= 40 and x.lower() not in TOPIC_DROP]

    def enrich_topics():
        nonlocal topics
        topics = topic_words(cache, existing)
        enrich([{"word": x} for t in topics for x in topics[t]], cache)
        review_topics()

    review_topics()

    top_up("từ chủ đề", [(t, d) for t, _v, d in TOPICS], "topics", cache, existing,
           lambda tid: sum(tok(tid, x) for x in topics.get(tid, [])),
           ask_topic, enrich_topics, TOPIC_TARGET)

    print("4) Cụm từ Writing & Speaking…", flush=True)
    taken = existing | {x.lower() for tid in topics for x in topics[tid]}
    phrases = phrase_list(cache, taken)
    enrich_phrases(phrases, cache)
    pstore = cache["phrase_entries"]
    plvl = lambda pid, x: (pstore.get(f"{pid}|{x.lower()}") or {}).get("level")
    pmeta = {pid: (skill, desc) for pid, _v, skill, desc in PHRASE_SETS}
    pok = lambda pid, x: plvl(pid, x) in KEEP_LEVELS and cache.get("review", {}).get(f"{pid}|{x.lower()}") is True

    def review_phrases():
        review_natural(cache, [(f"{pid}|{x.lower()}", x, f"{'written' if pmeta[pid][0] == 'writing' else 'spoken'} phrase for {pmeta[pid][1]}")
                               for pid in phrases for x in phrases[pid] if plvl(pid, x) in KEEP_LEVELS])

    def ask_phrase(pid, desc, have):
        skill = pmeta[pid][0]
        style = "formal written academic English" if skill == "writing" else "natural, fluent spoken English"
        data = llm_json(
            f"List 30 MORE sophisticated English phrases (3-7 words) for: {desc}.\n"
            f"Register: {style}. Level: C1-C2 only — what band 7.5-9 candidates use, precise and less common, "
            "but still natural (no outdated or forced idioms). NO basic B1-B2 phrases such as 'in my opinion', "
            "'I think that', 'increased a lot'. No placeholders (sb/sth/X/...). Do not repeat any of these: "
            + json.dumps(have[-120:], ensure_ascii=False) + '\nReturn JSON: {"phrases": ["..."]}',
            max_tokens=1500, temperature=0.6)
        out = [re.sub(r"\s+", " ", str(x)).strip(" .,;") for x in data.get("phrases") or []]
        return [x for x in out if 2 <= len(x.split()) <= 8 and not re.search(r"\b(sb|sth|X)\b|\.\.\.|…|/", x)]

    def enrich_phr():
        nonlocal phrases
        phrases = phrase_list(cache, taken)
        enrich_phrases(phrases, cache)
        review_phrases()

    review_phrases()
    top_up("cụm từ", [(pid, d) for pid, _v, _s, d in PHRASE_SETS], "phrases", cache, taken,
           lambda pid: sum(pok(pid, x) for x in phrases.get(pid, [])),
           ask_phrase, enrich_phr, PHRASE_SIZE)

    vocab = [w for w in old if w["level"] in KEEP_LEVELS]
    # Giữ nguyên id đã phát hành (vocab_progress trỏ theo id): từ cũ lấy lại id cũ,
    # từ mới nhận id sau id lớn nhất — không bao giờ đánh số lại.
    prev_ids = {(w["source"], w["category"], w["word"].lower()): w["id"]
                for w in extract_array(src_text, "vocabulary") if w["id"] > 635}
    next_id = max_issued + 1
    categories = [{"id": "all", "label": "Tất cả", "group": "all", "count": None}]
    counts: dict = {}

    def add(word, category, topic_en, source, entry=None, **extra):
        nonlocal next_id
        e = entry or store.get(word.lower())
        if not e or e.get("level") not in KEEP_LEVELS:
            return
        key = (source, category, word.lower())
        if key in prev_ids:
            wid = prev_ids[key]
        else:
            wid, next_id = next_id, next_id + 1
        vocab.append({
            "id": wid, "word": word, "pos": e["pos"], "vietnamese": e["vietnamese"],
            "example": e["example"], "topic": topic_en, "category": category,
            "ipa": to_ipa(word), "source": source, "level": e["level"],
            "collocations": e["collocations"], "family": e["family"], **extra,
        })
        counts[category] = counts.get(category, 0) + 1

    for a in sorted(awl_words, key=lambda a: a["sublist"]):
        add(a["word"], f"awl-{a['sublist']}", f"AWL Sublist {a['sublist']}", "awl", sublist=a["sublist"])
    per = -(-len(nawl_words) // NAWL_PARTS)
    for i, n in enumerate(nawl_words):
        part = i // per + 1
        add(n["word"], f"nawl-{part}", f"NAWL Part {part}", "nawl", sublist=part)
    for tid, _vi, desc in TOPICS:
        for x in [x for x in topics[tid] if tok(tid, x)][:TOPIC_TARGET]:
            add(x, tid, desc, "topic")

    for pid, _vi, skill, desc in PHRASE_SETS:
        for x in [x for x in phrases[pid] if pok(pid, x)][:PHRASE_SIZE]:
            e = pstore.get(f"{pid}|{x.lower()}")
            if e:
                add(x, pid, desc, "phrase", entry=e, skill=skill, note=e["note"])

    for s in range(1, 11):
        categories.append({"id": f"awl-{s}", "label": f"AWL – Sublist {s}", "group": "awl", "count": counts.get(f"awl-{s}", 0)})
    for p in range(1, NAWL_PARTS + 1):
        categories.append({"id": f"nawl-{p}", "label": f"NAWL – Phần {p}", "group": "nawl", "count": counts.get(f"nawl-{p}", 0)})
    for tid, vi, _d in TOPICS:
        categories.append({"id": tid, "label": vi, "group": "topic", "count": counts.get(tid, 0)})
    for pid, vi, skill, _d in PHRASE_SETS:
        categories.append({"id": pid, "label": vi, "group": "phrase", "skill": skill, "count": counts.get(pid, 0)})
    for cid, vi in OLD_CATEGORY_LABELS.items():
        categories.append({"id": cid, "label": vi, "group": "basic",
                           "count": sum(1 for w in vocab if w["category"] == cid)})

    vocab.sort(key=lambda w: w["id"])
    header = (
        "// Sinh bởi scripts/build_ielts_vocab.py — sửa ở script rồi chạy lại, không chỉnh tay.\n"
        "// Danh sách từ: Academic Word List (Coxhead, 2000); New Academic Word List 1.2\n"
        "// (Browne, Culligan & Phillips, CC BY-SA 4.0, newgeneralservicelist.com); từ chủ đề IELTS.\n"
        "// Nghĩa, câu ví dụ, collocation, cụm từ Writing/Speaking do AI sinh. source: basic | awl | nawl | topic | phrase.\n"
    )
    DEST.write_text(
        header
        + "export const categories = " + json.dumps(categories, ensure_ascii=False, indent=2) + ";\n\n"
        + "export const vocabulary = " + json.dumps(vocab, ensure_ascii=False, indent=2) + ";\n\n"
        + f"export const maxIssuedId = {max(max_issued, *[w['id'] for w in vocab])};\n",
        "utf-8")

    by_src: dict = {}
    for w in vocab:
        by_src[w["source"]] = by_src.get(w["source"], 0) + 1
    print(f"Xong: {len(vocab)} mục C1–C2 {by_src}. Ghi {DEST.relative_to(ROOT)}")
    if unfixed:
        print("Các trường chưa sửa được dính chữ:")
        for i, f, v in unfixed[:60]:
            print(f"  #{i} {f}: {v}")


if __name__ == "__main__":
    main()
