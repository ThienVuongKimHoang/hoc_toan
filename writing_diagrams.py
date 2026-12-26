"""Đề Writing Task 1 dạng sơ đồ: QUY TRÌNH (process) và BẢN ĐỒ (map).

Khác biểu đồ số liệu, hai dạng này không có labels/series. Mọi thứ AI dễ làm sai
thì code quyết định hoặc tự tính:
  - code chọn số bước, quy trình thẳng hay vòng tuần hoàn, số thay đổi trên bản đồ;
  - bản đồ là lưới GRID_W × GRID_H ô (bắc ở trên). Code cắt phần tràn lưới, bỏ ô chồng nhau,
    rồi tự tính vị trí theo hướng la bàn và danh sách thay đổi (thêm/bỏ/đổi/giữ nguyên).
    Bước soát đề và bước chấm đều dựa vào danh sách code tính này, không để model tự so 2 bản đồ.
"""
from __future__ import annotations

import random
import re

DIAGRAM_TYPES = ("process", "map")
GRID_W, GRID_H = 10, 7

MAP_KINDS = ("building", "housing", "shop", "school", "hospital", "park", "trees", "farmland",
             "water", "road", "carpark", "sports", "beach", "path")
# Ô được phép đè lên nhau: đường giao đường, lối đi băng qua công viên…
_LINEAR = {"road", "path"}


# ─── Các bước viết riêng cho từng dạng (giữ nguyên key để frontend ghép đoạn như cũ) ──

PROCESS_STEPS = [
    {"key": "intro", "label": "Mở bài – paraphrase đề",
     "instruction": "Viết 1 câu giới thiệu sơ đồ bằng cách diễn đạt lại đề (đổi từ, đổi cấu trúc), KHÔNG chép nguyên văn."},
    {"key": "overview", "label": "Overview – tổng quan quy trình",
     "instruction": "Viết 1–2 câu nêu quy trình có bao nhiêu giai đoạn, bắt đầu bằng gì và kết thúc bằng gì "
                    "(vòng tuần hoàn thì nói nó lặp lại). Không đi vào chi tiết từng bước."},
    {"key": "detail1", "label": "Chi tiết 1 – các giai đoạn đầu",
     "instruction": "Mô tả các bước đầu theo đúng thứ tự, dùng câu bị động (is dug, are heated) và từ nối trình tự (first, then, after that)."},
    {"key": "detail2", "label": "Chi tiết 2 – các giai đoạn giữa",
     "instruction": "Mô tả các bước tiếp theo, nối các bước bằng once / after / before + V-ing hoặc mệnh đề quan hệ."},
    {"key": "compare", "label": "Chi tiết 3 – giai đoạn cuối",
     "instruction": "Mô tả các bước cuối (finally, in the final stage) và nêu sản phẩm cuối cùng, hoặc vòng lặp quay lại bước đầu."},
]

MAP_STEPS = [
    {"key": "intro", "label": "Mở bài – paraphrase đề",
     "instruction": "Viết 1 câu giới thiệu bản đồ bằng cách diễn đạt lại đề (đổi từ, đổi cấu trúc), KHÔNG chép nguyên văn."},
    {"key": "overview", "label": "Overview – thay đổi lớn nhất",
     "instruction": "Viết 1–2 câu nêu thay đổi tổng thể nổi bật (vd. từ vùng nông thôn thành khu dân cư, thêm nhiều tiện ích). "
                    "Không tả chi tiết vị trí."},
    {"key": "detail1", "label": "Chi tiết 1 – một khu vực",
     "instruction": "Mô tả thay đổi ở một khu vực, nói rõ vị trí (in the north-west, to the east of…) và dùng bị động "
                    "(was demolished, was replaced by, was built)."},
    {"key": "detail2", "label": "Chi tiết 2 – khu vực khác",
     "instruction": "Mô tả thay đổi ở khu vực còn lại, có vị trí và động từ chỉ thay đổi (was converted into, was extended)."},
    {"key": "compare", "label": "Điều giữ nguyên / so sánh trước–sau",
     "instruction": "Viết 1 câu nêu những gì không đổi, hoặc so sánh tổng thể trước và sau (whereas, while, remained unchanged)."},
]

# Thêm vào đề bài chấm từng câu: tiêu chí riêng của dạng
GRADING_FOCUS = {
    "process": "This is a PROCESS diagram: there are no numbers to compare. Accuracy = stages in the right order with nothing invented. "
               "Good answers use the passive voice and sequencing language; an overview must state the number of stages and the start/end point.",
    "map": "This is a MAP question: accuracy = correct features, correct direction of change (added / removed / converted / unchanged) "
           "and correct locations, judged against MAP CHANGES computed by code. Good answers use location language and the passive voice.",
}


def steps_for(ctype: str) -> list:
    return [dict(s) for s in (PROCESS_STEPS if ctype == "process" else MAP_STEPS)]


# ─── Quy trình ───────────────────────────────────────────────────────────────

def plan_process() -> dict:
    kind, cyclical = random.choice([("manmade", False)] * 5 + [("natural", True)] * 3 + [("natural", False)] * 2)
    n = random.randint(6, 9) if cyclical else random.randint(6, 11)
    return {"kind": kind, "cyclical": cyclical, "stages": n}


def process_request(plan: dict, topic: str, hints_tpl: str, step_keys: str) -> tuple[str, str]:
    kind = ("a NATURAL process (e.g. a life cycle, the water cycle, how a natural material forms)"
            if plan["kind"] == "natural" else
            "a MANUFACTURING / man-made process (e.g. how a product is made, recycled or processed)")
    shape = "CYCLICAL — the last stage leads back to the first" if plan["cyclical"] else "LINEAR — a clear start and end"
    size = f"EXACTLY {plan['stages']} stages"
    user = f"""Create ONE realistic IELTS Academic Writing Task 1 PROCESS diagram question related to "{topic}".
It must be {kind}, {shape}, with {size}.
Stages must be concrete and in a strict order, the kind a student can describe with the passive voice
(e.g. "clay is dug", "the mixture is heated to 1300°C"). Some stages may give a small detail (temperature, time, machine).

Return ONLY JSON:
{{
  "topic": "short English topic, 2-5 words",
  "question": "The diagram below shows ... Summarise the information by selecting and reporting the main features, and make comparisons where relevant.",
  "chart": {{
    "type": "process",
    "title": "diagram title",
    "stages": [{{"label": "2-6 word stage name as on a real diagram, e.g. 'Clay dug from ground'", "note": "optional detail of at most 5 words (e.g. '1300°C', 'for 2 days', 'by conveyor belt') or empty string"}}]
  }},
  "hints": {hints_tpl},
  "keyFeatures": ["2-4 main features a good overview should mention, in Vietnamese (number of stages, start, end, cyclical or not, main phases)"],
  "usefulPhrases": ["6-10 useful English phrases for describing THIS process (passive verbs, sequencers)"]
}}
"hints" must have one key per step: {step_keys}. Each hint is 1 short sentence in VIETNAMESE telling the student what to write for that step for THIS diagram (which stages to cover; do NOT give the full answer sentence)."""
    return user, size


def _short(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= n:
        return text
    return re.sub(r"[\s,;:–-]+\S*$", "", text[:n + 1]).rstrip(" ,;:")


def clean_process(chart: dict, plan: dict | None = None) -> dict:
    stages = []
    for s in chart.get("stages") or []:
        if isinstance(s, str):
            s = {"label": s}
        if not isinstance(s, dict):
            continue
        label = re.sub(r"\s+", " ", str(s.get("label") or "")).strip()[:60]
        if label:
            stages.append({"label": label, "note": _short(str(s.get("note") or ""), 44)})
    stages = stages[:12]
    if len(stages) < 4:
        raise ValueError("AI sinh sơ đồ quy trình thiếu bước, vui lòng tạo lại đề.")
    cyc = chart.get("cyclical")
    return {
        "type": "process",
        "title": str(chart.get("title") or ""),
        "cyclical": bool(plan["cyclical"] if plan else cyc),
        "kind": (plan or {}).get("kind") or str(chart.get("kind") or ""),
        "stages": stages,
    }


def process_text(chart: dict) -> str:
    lines = [f"process diagram: {chart.get('title', '')} "
             f"({len(chart['stages'])} stages, {'cyclical — the last stage leads back to stage 1' if chart.get('cyclical') else 'linear'})"]
    for i, s in enumerate(chart["stages"], 1):
        lines.append(f"{i}. {s['label']}" + (f" ({s['note']})" if s.get("note") else ""))
    return "\n".join(lines)


def process_facts(chart: dict) -> str:
    st = chart["stages"]
    return (f"Number of stages: {len(st)}. Starts with: {st[0]['label']}. Ends with: {st[-1]['label']}. "
            f"{'Cyclical: yes, it repeats from stage 1.' if chart.get('cyclical') else 'Cyclical: no.'}")


# ─── Bản đồ ──────────────────────────────────────────────────────────────────

def plan_map() -> dict:
    # AI tự chọn thì gần như chỉ "chuyển đổi" 2-3 chỗ → code định sẵn số từng loại thay đổi
    added, removed, converted = random.randint(1, 3), random.randint(0, 2), random.randint(1, 3)
    while added + removed + converted < 4:
        converted += 1
    return {"features": random.randint(7, 10), "added": added, "removed": removed, "converted": converted,
            "changes": added + removed + converted, "span": random.choice([10, 15, 20, 25, 30, 40])}


def map_request(plan: dict, topic: str, hints_tpl: str, step_keys: str) -> tuple[str, str]:
    size = (f"2 maps (before and after, about {plan['span']} years apart), each with {plan['features']}±2 features, "
            f"and EXACTLY {plan['changes']} changes between them: {plan['added']} feature(s) ADDED (built on land that is empty "
            f"on the first map, or on open land such as farmland/trees that shrinks), {plan['removed']} feature(s) REMOVED "
            f"(gone completely, leaving open space), {plan['converted']} feature(s) CONVERTED into something else (same id)")
    user = f"""Create ONE realistic IELTS Academic Writing Task 1 MAP question (a place that changed over time) related to "{topic}"
— e.g. a town centre, village, island resort, university campus, park, industrial area or coastline.
Use {size}. A change = a feature added, removed, converted into something else (same id, new label/kind), moved or enlarged.
Every other feature stays exactly the same (same id, label, kind and position) on both maps.
Natural features (water, beach, river) normally stay unchanged. Leave some empty cells on the first map for new development.
An added feature gets a NEW id that does not exist on the first map; a removed feature's id does not appear on the second map.

The map is a grid {GRID_W} columns (x = 0..{GRID_W - 1}, west → east) × {GRID_H} rows (y = 0..{GRID_H - 1}, north → south).
Each feature is a rectangle: top-left cell (x, y), width w, height h, fully inside the grid.
Features must NOT overlap each other, and buildings/areas must NOT sit on a road — only "road"/"path" may cross other roads/paths.
Roads are long thin strips (w=1 or h=1) and usually span most of the map. Use realistic sizes.
kind must be one of: {", ".join(MAP_KINDS)}.

Return ONLY JSON:
{{
  "topic": "short English topic, 2-5 words",
  "question": "The maps below show ... in <year> and <year>. Summarise the information by selecting and reporting the main features, and make comparisons where relevant.",
  "chart": {{
    "type": "map",
    "title": "map title",
    "maps": [
      {{"name": "<earlier year>", "features": [{{"id": "f1", "label": "1-3 word label, e.g. 'Fishing village'", "kind": "housing", "x": 0, "y": 0, "w": 3, "h": 2}}]}},
      {{"name": "<later year or 'Present'>", "features": [...]}}
    ]
  }},
  "hints": {hints_tpl},
  "keyFeatures": ["2-4 main features a good overview should mention, in Vietnamese"],
  "usefulPhrases": ["6-10 useful English phrases for THIS map (location language, passive verbs of change)"]
}}
"hints" must have one key per step: {step_keys}. Each hint is 1 short sentence in VIETNAMESE telling the student what to write for that step for THIS map (which changes/areas to cover; do NOT give the full answer sentence)."""
    return user, size


def _int(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return default


def _overlap(a, b) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def _clip(feat: dict, road: dict):
    """Khối đè lên đường: giữ phần lớn nhất nằm ngoài đường (trên/dưới/trái/phải), không còn thì bỏ."""
    x, y, w, h = feat["x"], feat["y"], feat["w"], feat["h"]
    parts = [
        (x, y, w, road["y"] - y), (x, road["y"] + road["h"], w, y + h - road["y"] - road["h"]),
        (x, y, road["x"] - x, h), (road["x"] + road["w"], y, x + w - road["x"] - road["w"], h),
    ]
    parts = [p for p in parts if p[2] > 0 and p[3] > 0]
    if not parts:
        return None
    px, py, pw, ph = max(parts, key=lambda p: p[2] * p[3])
    return {**feat, "x": px, "y": py, "w": pw, "h": ph}


def _clean_features(raw) -> list:
    out, seen = [], set()
    # xử lý đường trước để khối đè lên đường bị cắt, dù AI liệt kê đường ở đâu
    raw = sorted([f for f in (raw or []) if isinstance(f, dict)],
                 key=lambda f: str(f.get("kind") or "").strip().lower() not in _LINEAR)
    for i, f in enumerate(raw):
        label = re.sub(r"\s+", " ", str(f.get("label") or "")).strip()[:28]
        if not label:
            continue
        kind = str(f.get("kind") or "").strip().lower().replace(" ", "")
        kind = {"carpark": "carpark", "parking": "carpark", "car_park": "carpark", "houses": "housing",
                "forest": "trees", "woodland": "trees", "lake": "water", "river": "water", "sea": "water",
                "farm": "farmland", "field": "farmland", "shops": "shop", "sport": "sports"}.get(kind, kind)
        if kind not in MAP_KINDS:
            kind = "building"
        x = _int(f.get("x"), 0, GRID_W - 1, 0)
        y = _int(f.get("y"), 0, GRID_H - 1, 0)
        feat = {"id": str(f.get("id") or f"f{i + 1}")[:12], "label": label, "kind": kind, "x": x, "y": y,
                "w": _int(f.get("w"), 1, GRID_W - x, 1), "h": _int(f.get("h"), 1, GRID_H - y, 1)}
        if feat["id"] in seen:
            feat["id"] += f"_{i}"
        if kind not in _LINEAR:
            for road in [o for o in out if o["kind"] in _LINEAR]:
                if feat and _overlap(road, feat):
                    feat = _clip(feat, road)
            if not feat:
                continue
        # khối đặc chồng lên khối đặc đã có → bỏ (đường/lối đi thì cho cắt qua)
        if kind not in _LINEAR and any(o["kind"] not in _LINEAR and _overlap(o, feat) for o in out):
            continue
        seen.add(feat["id"])
        out.append(feat)
    # vẽ đường trước để khối nhà nằm đè lên
    return sorted(out, key=lambda f: f["kind"] not in _LINEAR)


def clean_map(chart: dict) -> dict:
    maps = []
    for m in (chart.get("maps") or [])[:2]:
        if isinstance(m, dict):
            feats = _clean_features(m.get("features"))
            if len(feats) >= 3:
                maps.append({"name": str(m.get("name") or "")[:30], "features": feats})
    if len(maps) != 2:
        raise ValueError("AI sinh bản đồ thiếu dữ liệu, vui lòng tạo lại đề.")
    out = {"type": "map", "title": str(chart.get("title") or ""), "grid": [GRID_W, GRID_H], "maps": maps}
    out["changes"] = map_changes(out)
    if len(out["changes"]["changed"]) + len(out["changes"]["added"]) + len(out["changes"]["removed"]) < 2:
        raise ValueError("Hai bản đồ gần như không khác nhau, vui lòng tạo lại đề.")
    return out


def _where(f) -> str:
    cx, cy = f["x"] + f["w"] / 2, f["y"] + f["h"] / 2
    ns = "north" if cy < GRID_H / 3 else "south" if cy > GRID_H * 2 / 3 else ""
    ew = "west" if cx < GRID_W / 3 else "east" if cx > GRID_W * 2 / 3 else ""
    if f["kind"] in _LINEAR and (f["w"] >= GRID_W * 0.6 or f["h"] >= GRID_H * 0.6):
        return "running " + ("east–west" if f["w"] >= f["h"] else "north–south") + (f" across the {ns or 'centre'}" if f["w"] >= f["h"] else f" through the {ew or 'centre'}")
    return f"in the {ns + '-' + ew if ns and ew else ns or ew or 'centre'}"


def _key(f) -> str:
    return f["label"].lower()


def map_changes(chart: dict) -> dict:
    """So 2 bản đồ bằng code. Ghép theo id, không có id trùng thì ghép theo nhãn."""
    a, b = chart["maps"]
    fa, fb = list(a["features"]), list(b["features"])
    pairs, used = [], set()
    for f in fa:
        g = next((g for g in fb if g["id"] == f["id"] and id(g) not in used), None) \
            or next((g for g in fb if _key(g) == _key(f) and id(g) not in used), None)
        if g:
            used.add(id(g))
        pairs.append((f, g))
    added = [g for g in fb if id(g) not in used]
    out = {"added": [], "removed": [], "changed": [], "unchanged": []}
    for f, g in pairs:
        if g is None:
            out["removed"].append(f"{f['label']} ({f['kind']}, {_where(f)})")
            continue
        notes = []
        if _key(f) != _key(g) or f["kind"] != g["kind"]:
            notes.append(f"converted into {g['label']} ({g['kind']})")
        if (f["x"], f["y"]) != (g["x"], g["y"]) and _where(f) != _where(g):
            notes.append(f"moved from {_where(f)} to {_where(g)}")
        area_a, area_b = f["w"] * f["h"], g["w"] * g["h"]
        if area_b > area_a * 1.3:
            notes.append(f"enlarged (about x{area_b / area_a:.1f})")
        elif area_b < area_a * 0.75:
            notes.append("reduced in size")
        if notes:
            out["changed"].append(f"{f['label']} ({f['kind']}, {_where(f)}): " + "; ".join(notes))
        else:
            out["unchanged"].append(f"{f['label']} ({_where(f)})")
    for g in added:
        out["added"].append(f"{g['label']} ({g['kind']}, {_where(g)})")
    return out


def map_text(chart: dict) -> str:
    lines = [f"map: {chart.get('title', '')} (north is at the top)"]
    for m in chart["maps"]:
        lines.append(f"Map '{m['name']}':")
        for f in m["features"]:
            lines.append(f"- {f['label']} ({f['kind']}) {_where(f)}")
    return "\n".join(lines) + "\n" + map_facts(chart, header=True)


def map_facts(chart: dict, header: bool = False) -> str:
    a, b = chart["maps"]
    ch = chart.get("changes") or map_changes(chart)
    lines = [f"MAP CHANGES from '{a['name']}' to '{b['name']}' (computed by code, always correct):"] if header else []
    for k, title in (("added", "Added"), ("removed", "Removed"), ("changed", "Changed"), ("unchanged", "Unchanged")):
        lines.append(f"{title}: " + ("; ".join(ch[k]) if ch[k] else "none"))
    return "\n".join(lines)


# ─── Chung ───────────────────────────────────────────────────────────────────

def plan(ctype: str) -> dict:
    return plan_process() if ctype == "process" else plan_map()


def request(ctype: str, p: dict, topic: str, hints_tpl: str, step_keys: str) -> tuple[str, str]:
    return (process_request if ctype == "process" else map_request)(p, topic, hints_tpl, step_keys)


def size_ok(ctype: str, p: dict, chart: dict) -> tuple[bool, str]:
    """Đề có đúng khung code đã chọn không (để hỏi lại AI 1 lần)."""
    if ctype == "process":
        n = len(chart.get("stages") or [])
        return n == p["stages"], f"{n} stages"
    maps = chart.get("maps") or []
    if len(maps) != 2:
        return False, f"{len(maps)} maps"
    try:
        c = map_changes(clean_map(chart))
    except ValueError:
        return False, "maps that are unusable (overlapping features or almost no differences)"
    n = len(c["added"]) + len(c["removed"]) + len(c["changed"])
    return abs(n - p["changes"]) <= 1, f"{n} changes (features overlapping each other were dropped)"


def clean(ctype: str, chart: dict, p: dict | None = None) -> dict:
    return clean_process(chart, p) if ctype == "process" else clean_map(chart)


def to_text(chart: dict) -> str:
    return process_text(chart) if chart.get("type") == "process" else map_text(chart)


def facts(chart: dict) -> str:
    return process_facts(chart) if chart.get("type") == "process" else map_facts(chart)
