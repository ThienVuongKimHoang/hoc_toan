"""
Luyện Writing IELTS — thử nghiệm riêng tư (cùng tài khoản với "Ôn luyện IELTS").

  1. Sinh đề chuẩn IELTS Academic: Task 1 (biểu đồ — số liệu JSON, frontend tự vẽ SVG)
     và Task 2 (essay).
  2. Luyện từng câu lẻ theo các bước dựng bài (mở bài → overview → chi tiết …),
     mỗi câu được chấm band + chỉ lỗi + gợi ý sửa.
  3. Chấm cả bài theo 4 tiêu chí — dùng lại ielts_grading.grade_essay.

Model chính là Qwen tự host trên GPU (endpoint OpenAI-compatible, cấu hình qua
WRITING_LLM_BASE_URL / WRITING_LLM_API_KEY / WRITING_LLM_MODEL trong .env).
GPU không với tới được → rơi về Groq (truyền hàm groq_chat từ api.py để giữ
nguyên cơ chế xoay vòng key khi bị rate-limit).
"""
from __future__ import annotations

import json
import os
import random
import re
from typing import Callable, Optional

import httpx
from dotenv import load_dotenv

import ielts_grading as ielts
import writing_diagrams as wd

# Docker nạp .env qua env_file; chạy uvicorn trực tiếp thì tự đọc (không ghi đè biến đã có)
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

FALLBACK_MODEL = "openai/gpt-oss-120b"     # Groq — chỉ dùng khi GPU lỗi
GPU_TIMEOUT = httpx.Timeout(120.0, connect=10.0)
SEED = 42                                  # cố định để cùng đầu vào → cùng kết quả


def _gpu_config() -> tuple[str, str, str]:
    base = (os.getenv("WRITING_LLM_BASE_URL") or "").rstrip("/")
    key = os.getenv("WRITING_LLM_API_KEY") or ""
    model = os.getenv("WRITING_LLM_MODEL") or "qwen4-35b-a3b"
    return base, key, model


def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


def parse_json(raw: str) -> dict:
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", _strip_think(raw).strip(), flags=re.IGNORECASE)
    try:
        return json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise ValueError("AI trả về dữ liệu không đúng định dạng JSON.")


class LLM:
    """Gọi GPU trước, lỗi thì Groq. `last_model` ghi lại model thực sự đã trả lời.

    Có thêm `.chat.completions.create(...)` kiểu SDK OpenAI để truyền thẳng vào
    ielts_grading.grade_essay (hàm đó nhận một client và tự gọi create)."""

    def __init__(self, groq_chat: Optional[Callable] = None):
        self.groq_chat = groq_chat
        self.last_model = None
        self.chat = self                 # client.chat.completions.create(...)
        self.completions = self

    def complete(self, messages: list, *, temperature: float = 0.3, max_tokens: int = 2000,
                 json_mode: bool = True) -> str:
        base, key, model = _gpu_config()
        gpu_err = None
        if base:
            body = {
                "model": model, "messages": messages, "temperature": temperature,
                "max_tokens": max_tokens, "seed": SEED,
                # Qwen: tắt chế độ suy nghĩ — nhanh hơn nhiều và không lẫn <think> vào JSON
                "chat_template_kwargs": {"enable_thinking": False},
            }
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            try:
                r = httpx.post(f"{base}/chat/completions", json=body, timeout=GPU_TIMEOUT,
                               headers={"Authorization": f"Bearer {key}"} if key else {})
                r.raise_for_status()
                content = r.json()["choices"][0]["message"].get("content") or ""
                if content.strip():
                    self.last_model = model
                    return _strip_think(content)
                gpu_err = RuntimeError("GPU trả về nội dung rỗng")
            except Exception as e:      # mạng/tunnel chết, 5xx, timeout … → fallback
                gpu_err = e
        if not self.groq_chat:
            raise RuntimeError(f"Không gọi được model chấm bài trên GPU: {gpu_err}")
        extra = {"response_format": {"type": "json_object"}} if json_mode else {}
        extra["seed"] = SEED
        resp = self.groq_chat(model=FALLBACK_MODEL, messages=messages,
                              temperature=temperature, max_tokens=max_tokens, **extra)
        self.last_model = FALLBACK_MODEL
        return resp.choices[0].message.content or ""

    # ── shim kiểu SDK cho ielts_grading.grade_essay ──
    def create(self, *, model=None, messages, temperature=0.3, max_tokens=2000, response_format=None, **_):
        text = self.complete(messages, temperature=temperature, max_tokens=max_tokens,
                             json_mode=bool(response_format))

        class _Msg:  # noqa: D401 — đối tượng tối thiểu giống resp.choices[0].message
            content = text

        class _Choice:
            message = _Msg()

        class _Resp:
            choices = [_Choice()]

        return _Resp()

    def json(self, messages: list, *, temperature: float = 0.3, max_tokens: int = 2000) -> dict:
        last = None
        for attempt in range(2):
            try:
                return parse_json(self.complete(messages, temperature=temperature + 0.2 * attempt,
                                                max_tokens=max_tokens))
            except ValueError as e:
                last = e
        raise last


# ─── Các bước luyện câu ───────────────────────────────────────────────────────
# Khung cố định (để giao diện ổn định); AI chỉ bổ sung "hint" riêng cho từng đề.

TASK1_STEPS = [
    {"key": "intro", "label": "Mở bài – paraphrase đề",
     "instruction": "Viết 1 câu giới thiệu biểu đồ bằng cách diễn đạt lại đề (đổi từ, đổi cấu trúc), KHÔNG chép nguyên văn."},
    {"key": "overview", "label": "Overview – xu hướng chính",
     "instruction": "Viết 1–2 câu nêu đặc điểm nổi bật nhất (xu hướng chung, mục cao nhất/thấp nhất). Không đưa số liệu chi tiết."},
    {"key": "detail1", "label": "Chi tiết 1 – mô tả số liệu",
     "instruction": "Viết 1 câu mô tả một nhóm số liệu cụ thể, có trích số và dùng từ chỉ xu hướng/so sánh chính xác."},
    {"key": "detail2", "label": "Chi tiết 2 – mô tả số liệu",
     "instruction": "Viết 1 câu mô tả nhóm số liệu còn lại, có trích số."},
    {"key": "compare", "label": "So sánh",
     "instruction": "Viết 1 câu so sánh hai đối tượng/mốc thời gian (whereas, while, compared with, twice as … as …)."},
]

TASK2_STEPS = [
    {"key": "paraphrase", "label": "Mở bài – paraphrase đề",
     "instruction": "Viết 1 câu giới thiệu chủ đề bằng cách diễn đạt lại đề bài."},
    {"key": "thesis", "label": "Thesis – nêu quan điểm",
     "instruction": "Viết 1 câu nêu rõ quan điểm/hướng trả lời của bạn cho toàn bài."},
    {"key": "bp1_topic", "label": "Thân bài 1 – câu chủ đề",
     "instruction": "Viết câu chủ đề cho đoạn thân bài 1 (luận điểm chính thứ nhất)."},
    {"key": "bp1_support", "label": "Thân bài 1 – giải thích / ví dụ",
     "instruction": "Viết 1 câu giải thích hoặc đưa ví dụ cụ thể để chứng minh luận điểm 1."},
    {"key": "bp2_topic", "label": "Thân bài 2 – câu chủ đề",
     "instruction": "Viết câu chủ đề cho đoạn thân bài 2 (luận điểm thứ hai hoặc quan điểm đối lập)."},
    {"key": "bp2_support", "label": "Thân bài 2 – giải thích / ví dụ",
     "instruction": "Viết 1 câu giải thích hoặc ví dụ cho luận điểm 2."},
    {"key": "conclusion", "label": "Kết luận",
     "instruction": "Viết 1 câu kết luận, tóm lại quan điểm — không thêm ý mới."},
]

ESSAY_TYPES = {
    "opinion": "Opinion (To what extent do you agree or disagree?)",
    "discussion": "Discussion (Discuss both views and give your own opinion.)",
    "problem_solution": "Problem/Solution (What are the causes/problems? What solutions can be suggested?)",
    "advantages": "Advantages/Disadvantages (Do the advantages outweigh the disadvantages?)",
    "two_part": "Two-part question (two direct questions)",
}

CHART_TYPES = ("bar", "line", "pie", "table")
# Số đối tượng mỗi dạng, bám đề Cambridge thật. CODE bốc ngẫu nhiên rồi bắt AI theo đúng —
# để AI tự chọn thì gần như lúc nào cũng ra 3 đường/3 nhóm.
#   series: số đường (line) / nhóm cột (bar) / số hình tròn (pie) / số cột số liệu (table) — lặp = hay gặp hơn
#   labels: số mốc thời gian / hạng mục / phần của hình tròn / số hàng
CHART_SHAPES = {
    "line": {"series": [2, 3, 3, 4, 4, 5, 5, 6], "labels": (5, 9)},
    "bar": {"series": [1, 2, 2, 3, 3, 4], "labels": (3, 7)},
    "pie": {"series": [1, 2, 2, 3], "labels": (4, 7)},
    "table": {"series": [2, 3, 3, 4, 5], "labels": (3, 7)},
}
MAX_SERIES = 6
# Tỉ lệ ra từng dạng khi người học để "Ngẫu nhiên" — gần với tần suất đề thật
# (biểu đồ số liệu nhiều nhất, quy trình và bản đồ mỗi loại khoảng 1/7).
# Biểu đồ kết hợp (mixed): 2 biểu đồ cùng chủ đề, vd. đường + cột, tròn + bảng — đề thật hay có.
MIXED_PAIRS = [("line", "bar"), ("bar", "pie"), ("pie", "table"), ("line", "table"), ("bar", "table"), ("line", "pie")]
TASK1_TYPES = CHART_TYPES + ("mixed",) + wd.DIAGRAM_TYPES
TASK1_WEIGHTS = {"line": 2, "bar": 2, "pie": 1.5, "table": 1.5, "mixed": 1.2, "process": 1.3, "map": 1.2}

TOPIC_POOL = [
    "education", "technology", "environment", "health", "work and employment", "transport",
    "urbanisation", "crime", "media and advertising", "globalisation", "family", "tourism",
    "energy", "food and agriculture", "government spending", "culture and tradition", "sport",
]


def steps_for(task: str, chart_type: str = "") -> list:
    if task == "task1" and chart_type in wd.DIAGRAM_TYPES:
        return wd.steps_for(chart_type)
    return [dict(s) for s in (TASK1_STEPS if task == "task1" else TASK2_STEPS)]


# ─── Sinh đề ─────────────────────────────────────────────────────────────────

def _clean_chart(chart: dict) -> dict:
    """Ép dữ liệu biểu đồ về dạng frontend vẽ được: labels[], series[{name, values[number]}].
    Biểu đồ kết hợp: {"type": "mixed", "charts": [biểu đồ 1, biểu đồ 2]}."""
    if chart.get("type") == "mixed":
        subs = [_clean_chart(c) for c in (chart.get("charts") or [])[:2] if isinstance(c, dict)]
        if len(subs) != 2:
            raise ValueError("AI sinh biểu đồ kết hợp thiếu một biểu đồ, vui lòng tạo lại đề.")
        return {"type": "mixed", "title": str(chart.get("title") or ""), "charts": subs}
    ctype = chart.get("type") if chart.get("type") in CHART_TYPES else "bar"
    labels = [str(x) for x in (chart.get("labels") or [])][:12]
    series = []
    for s in (chart.get("series") or [])[:MAX_SERIES]:
        if not isinstance(s, dict):
            continue
        vals = []
        for v in (s.get("values") or [])[:len(labels)]:
            try:
                vals.append(float(v))
            except (TypeError, ValueError):
                vals.append(0.0)
        vals += [0.0] * (len(labels) - len(vals))
        series.append({"name": str(s.get("name") or ""), "values": vals})
    if not labels or not series:
        raise ValueError("AI sinh biểu đồ thiếu số liệu, vui lòng tạo lại đề.")
    if ctype == "pie":
        series = series[:3]           # tối đa 3 hình tròn đặt cạnh nhau
    return {
        "type": ctype,
        "title": str(chart.get("title") or ""),
        "unit": str(chart.get("unit") or ""),
        "xLabel": str(chart.get("xLabel") or ""),
        "labels": labels,
        "series": series,
    }


def _fmt_change(a: float, b: float) -> str:
    d = b - a
    ratio = f", x{b / a:.2f}" if a > 0 and b > 0 else ""
    return f"{a:g} -> {b:g} ({'+' if d >= 0 else ''}{d:g}{ratio})"


def chart_facts(chart: dict) -> str:
    """Các phép tính cơ bản trên số liệu biểu đồ (cao/thấp nhất, thay đổi, gấp mấy lần).
    Model hay tính nhẩm sai ("tăng nhanh nhất", "gấp đôi"), nên tính sẵn bằng code để nó
    đối chiếu thay vì tự cộng trừ."""
    if chart.get("type") in wd.DIAGRAM_TYPES:
        return wd.facts(chart)
    if chart.get("type") == "mixed":
        return "\n\n".join(f"Chart {i + 1} ({c['type']}: {c.get('title', '')}):\n{chart_facts(c)}"
                           for i, c in enumerate(chart.get("charts") or []))
    labels, series = chart["labels"], chart["series"]
    lines = []
    over_time = chart["type"] == "line" or all(re.search(r"\d{4}", str(l)) for l in labels)
    for s in series:
        v = s["values"]
        hi, lo = max(range(len(v)), key=v.__getitem__), min(range(len(v)), key=v.__getitem__)
        ranked = sorted(range(len(v)), key=lambda i: -v[i])
        lines.append(f"[{s['name']}] highest {labels[hi]}={v[hi]:g}, lowest {labels[lo]}={v[lo]:g}; "
                     f"order high->low: {', '.join(labels[i] for i in ranked)}")
        if over_time and len(labels) >= 2:
            lines.append(f"[{s['name']}] first->last label ({labels[0]} -> {labels[-1]}): {_fmt_change(v[0], v[-1])}")
    if len(series) >= 2:
        series_time = all(re.search(r"\d{4}", s["name"]) for s in series)
        for i, lab in enumerate(labels):
            col = [(s["name"], s["values"][i]) for s in series]
            hi, lo = max(col, key=lambda x: x[1]), min(col, key=lambda x: x[1])
            ranked = sorted(col, key=lambda x: -x[1])
            line = f"[{lab}] highest {hi[0]}={hi[1]:g}, lowest {lo[0]}={lo[1]:g}"
            if series_time:
                line += (f"; {series[0]['name']} -> {series[-1]['name']}: "
                         f"{_fmt_change(series[0]['values'][i], series[-1]['values'][i])}")
            else:
                line += "; order high->low: " + ", ".join(n for n, _ in ranked)
            lines.append(line)
    if len(series) >= 2 and series_time:
        diffs = [(lab, series[-1]["values"][i] - series[0]["values"][i]) for i, lab in enumerate(labels)]
        diffs.sort(key=lambda x: -x[1])
        lines.append(f"Change {series[0]['name']} -> {series[-1]['name']}, largest rise to largest fall: "
                     + ", ".join(f"{l} ({'+' if d >= 0 else ''}{d:g})" for l, d in diffs))
    if chart["type"] == "pie":
        lines.append("Totals: " + ", ".join(f"{s['name']}={sum(s['values']):g}" for s in series))
    return "\n".join(lines)


def _check_task1(llm: LLM, out: dict) -> dict:
    """Đối chiếu keyFeatures + gợi ý từng bước với số liệu thật; câu sai thì sửa hoặc bỏ.
    Gợi ý sai (vd. "bệnh tim đứng đầu ở cả 4 nước" trong khi Nigeria đứng đầu là bệnh
    hô hấp) nguy hiểm vì người học viết theo."""
    chart = out["chart"]
    hints = {s["key"]: s["hint"] for s in out["steps"] if s.get("hint")}
    try:
        data = llm.json([
            {"role": "system", "content": "You are a meticulous IELTS examiner checking a Task 1 answer key. Return ONLY valid JSON."},
            {"role": "user", "content": f"""=== DATA ===
{chart_to_text(chart)}

=== COMPUTED FACTS (calculated by code, always correct — trust these over your own arithmetic) ===
{chart_facts(chart)}

=== STATEMENTS TO CHECK (Vietnamese) ===
keyFeatures: {json.dumps(out["keyFeatures"], ensure_ascii=False)}
hints: {json.dumps(hints, ensure_ascii=False)}

Check every statement against the data and computed facts. Typical mistakes: claiming something is the highest/fastest/only when another item ties or beats it, "doubled" when it is x2.4, "in all countries" when one country differs, wrong direction of change, wrong numbers.
- If a statement is accurate, return it unchanged.
- If it is wrong, rewrite it in Vietnamese so it is accurate (keep the same purpose and length). A hint must still tell the student WHAT to write, not give the full sentence.
- keyFeatures must stay the 2-4 most important features of the data.

Return JSON: {{"keyFeatures": ["..."], "hints": {{"<key>": "..."}}, "errors": ["short note of each error you fixed"]}}"""},
        ], temperature=0.0, max_tokens=1500)
    except Exception:
        return out
    kf = [str(x).strip() for x in (data.get("keyFeatures") or []) if str(x).strip()]
    if 2 <= len(kf) <= 5:
        out["keyFeatures"] = kf
    new_hints = data.get("hints") if isinstance(data.get("hints"), dict) else {}
    for s in out["steps"]:
        h = str(new_hints.get(s["key"]) or "").strip()
        if s.get("hint") and h:
            s["hint"] = h
    out["checkedFacts"] = [str(e) for e in (data.get("errors") or [])][:8]
    return out


def _mixed_size(t: str) -> str:
    """Kích thước 1 biểu đồ con trong đề kết hợp — nhỏ hơn đề đơn vì có 2 biểu đồ."""
    n_s = random.choice({"line": [2, 3, 3, 4], "bar": [1, 2, 3], "pie": [1, 1, 2], "table": [2, 3]}[t])
    n_l = random.randint(*{"line": (5, 7), "bar": (3, 6), "pie": (4, 6), "table": (3, 5)}[t])
    return {
        "line": f"EXACTLY {n_s} lines over EXACTLY {n_l} time points",
        "bar": f"EXACTLY {n_l} categories and EXACTLY {n_s} series",
        "pie": f"EXACTLY {n_s} pie chart{'s' if n_s > 1 else ''} each split into EXACTLY {n_l} segments (percentages summing to 100)",
        "table": f"EXACTLY {n_l} rows and EXACTLY {n_s} numeric columns",
    }[t]


def generate_prompt(llm: LLM, task: str, topic_hint: str = "", chart_type: str = "") -> dict:
    topic = (topic_hint or "").strip()[:120] or random.choice(TOPIC_POOL)
    if task == "task1" and chart_type not in TASK1_TYPES:
        chart_type = random.choices(TASK1_TYPES, weights=[TASK1_WEIGHTS[t] for t in TASK1_TYPES])[0]
    diagram = task == "task1" and chart_type in wd.DIAGRAM_TYPES
    steps = steps_for(task, chart_type)
    step_keys = ", ".join(f'"{s["key"]}"' for s in steps)
    hints_tpl = json.dumps({s["key"]: "..." for s in steps})

    if diagram:
        plan = wd.plan(chart_type)
        user, size = wd.request(chart_type, plan, topic, hints_tpl, step_keys)
    elif task == "task1" and chart_type == "mixed":
        pair = random.choice(MIXED_PAIRS)
        sizes = [_mixed_size(t) for t in pair]
        n_series = n_labels = None
        size = "; ".join(f"chart {i + 1}: a {t} chart with {sz}" for i, (t, sz) in enumerate(zip(pair, sizes)))
        user = f"""Create ONE realistic IELTS Academic Writing Task 1 question about the topic "{topic}" that uses
TWO DIFFERENT charts about the same subject (a "mixed charts" task), like the real test:
{size}.
The two charts must be related (e.g. one shows a trend over time, the other a breakdown for one year) so the student
can link them in the overview. Data must be plausible with clear trends/contrasts; not every item behaves the same.

Return ONLY JSON:
{{
  "topic": "short English topic, 2-5 words",
  "question": "The {pair[0] if pair[0] != 'table' else 'table'} {'chart ' if pair[0] != 'table' else ''}below shows ... and the {pair[1]}{' chart' if pair[1] != 'table' else ''} shows ... Summarise the information by selecting and reporting the main features, and make comparisons where relevant.",
  "chart": {{
    "type": "mixed",
    "charts": [
      {{"type": "{pair[0]}", "title": "...", "unit": "...", "xLabel": "...", "labels": ["..."], "series": [{{"name": "...", "values": [numbers, one per label]}}]}},
      {{"type": "{pair[1]}", "title": "...", "unit": "...", "xLabel": "...", "labels": ["..."], "series": [{{"name": "...", "values": [numbers, one per label]}}]}}
    ]
  }},
  "hints": {hints_tpl},
  "keyFeatures": ["2-4 main features a good overview should mention (covering BOTH charts), in Vietnamese"],
  "usefulPhrases": ["6-10 useful English phrases/collocations for THIS task, incl. phrases linking two charts"]
}}
"hints" must have one key per step: {step_keys}. Each hint is 1 short sentence in VIETNAMESE telling the student what to write for that step for THESE charts (do NOT give the full answer sentence). Body paragraphs usually describe one chart each."""
    elif task == "task1":
        shape = CHART_SHAPES[chart_type]
        n_series = random.choice(shape["series"])
        n_labels = random.randint(*shape["labels"])
        if chart_type == "bar" and n_series >= 3:
            n_labels = min(n_labels, 6)           # ≤ 24 cột cho dễ đọc
        size = {
            "line": f"EXACTLY {n_series} lines (series) over EXACTLY {n_labels} time points (labels are years or months)",
            "bar": f"EXACTLY {n_labels} categories (labels) and EXACTLY {n_series} series"
                   + (" (one bar per category)" if n_series == 1 else " (grouped bars)"),
            "pie": f"EXACTLY {n_series} pie chart{'s' if n_series > 1 else ''} (series, e.g. different years or places), "
                   f"each split into EXACTLY {n_labels} segments (labels); values are percentages summing to 100 in each pie",
            "table": f"EXACTLY {n_labels} rows (labels) and EXACTLY {n_series} numeric columns (series)",
        }[chart_type]
        user = f"""Create ONE realistic IELTS Academic Writing Task 1 question about the topic "{topic}".
Use a {chart_type} chart with {size}.
The data must be plausible, with clear trends/contrasts so a student can write an overview, but not every
item should behave the same way (some rise, some fall or fluctuate, lines may cross).

Return ONLY JSON:
{{
  "topic": "short English topic, 2-5 words",
  "question": "The {chart_type if chart_type != 'table' else 'table'} below shows ... Summarise the information by selecting and reporting the main features, and make comparisons where relevant.",
  "chart": {{
    "type": "{chart_type}",
    "title": "chart title",
    "unit": "unit of the values, e.g. %, million tonnes, number of visitors (thousands)",
    "xLabel": "what the labels are, e.g. Year, Country",
    "labels": ["label1", "label2", "..."],
    "series": [{{"name": "series name", "values": [numbers, one per label]}}]
  }},
  "hints": {hints_tpl},
  "keyFeatures": ["2-4 main features a good overview should mention, in Vietnamese"],
  "usefulPhrases": ["6-10 useful English phrases/collocations for THIS chart"]
}}
"hints" must have one key per step: {step_keys}. Each hint is 1 short sentence in VIETNAMESE telling the student what to write for that step for THIS chart (do NOT give the full answer sentence)."""
    else:
        etype = random.choice(list(ESSAY_TYPES))
        user = f"""Create ONE realistic IELTS Academic Writing Task 2 question about the topic "{topic}".
Essay type: {ESSAY_TYPES[etype]}.

Return ONLY JSON:
{{
  "topic": "short English topic, 2-5 words",
  "essayType": "{etype}",
  "question": "the full task statement exactly as in a real IELTS exam, ending with the instruction line (e.g. 'To what extent do you agree or disagree?') and then 'Give reasons for your answer and include any relevant examples from your own knowledge or experience.'",
  "hints": {hints_tpl},
  "ideas": ["4-6 possible ideas/arguments in Vietnamese, each with the key English phrase in brackets"],
  "usefulPhrases": ["6-10 useful English phrases/collocations for THIS topic"]
}}
"hints" must have one key per step: {step_keys}. Each hint is 1 short sentence in VIETNAMESE telling the student what to write for that step (do NOT give the full answer sentence)."""

    msgs = [
        {"role": "system", "content": "You are an experienced IELTS examiner and question writer. Return ONLY valid JSON."},
        {"role": "user", "content": user},
    ]
    data = llm.json(msgs, temperature=0.8, max_tokens=3200 if diagram or chart_type == "mixed" else 2600)
    if diagram:
        ch = data.get("chart") if isinstance(data.get("chart"), dict) else {}
        ok, got = wd.size_ok(chart_type, plan, ch)
        if not ok:
            retry = llm.json(msgs + [
                {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                {"role": "user", "content": f"The diagram must have {size}. Yours has {got}. Return the corrected full JSON."},
            ], temperature=0.5, max_tokens=3200)
            rc = retry.get("chart") if isinstance(retry.get("chart"), dict) else {}
            if wd.size_ok(chart_type, plan, rc)[0]:
                data = retry
    elif task == "task1" and chart_type == "mixed":
        ch = data.get("chart") if isinstance(data.get("chart"), dict) else {}
        types = [c.get("type") for c in ch.get("charts") or [] if isinstance(c, dict)]
        if types != list(pair):
            retry = llm.json(msgs + [
                {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                {"role": "user", "content": f"chart.charts must be exactly two charts of types {list(pair)} in that order "
                                            f"({size}). Return the corrected full JSON."},
            ], temperature=0.5, max_tokens=3000)
            rc = retry.get("chart") if isinstance(retry.get("chart"), dict) else {}
            if [c.get("type") for c in rc.get("charts") or [] if isinstance(c, dict)] == list(pair):
                data = retry
    elif task == "task1":
        # model hay tự rút về 3 series → thử lại 1 lần nếu lệch số đối tượng đã chọn
        ch = data.get("chart") if isinstance(data.get("chart"), dict) else {}
        if len(ch.get("series") or []) != n_series or len(ch.get("labels") or []) != n_labels:
            retry = llm.json(msgs + [
                {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                {"role": "user", "content": f"The chart must have {size}. Yours has "
                                            f"{len(ch.get('series') or [])} series and {len(ch.get('labels') or [])} labels. "
                                            "Return the corrected full JSON."},
            ], temperature=0.5, max_tokens=2600)
            rc = retry.get("chart") if isinstance(retry.get("chart"), dict) else {}
            if len(rc.get("series") or []) == n_series and len(rc.get("labels") or []) == n_labels:
                data = retry

    hints = data.get("hints") if isinstance(data.get("hints"), dict) else {}
    for s in steps:
        s["hint"] = str(hints.get(s["key"]) or "")
    question = str(data.get("question") or "").strip()
    # Giao diện tự in "Write at least N words." — bỏ nếu model chèn vào đề
    question = re.sub(r"\s*Write at least \d+ words\.?\s*$", "", question, flags=re.IGNORECASE).strip()
    out = {
        "task": task,
        "topic": str(data.get("topic") or topic),
        "question": question,
        "steps": steps,
        "usefulPhrases": [str(x) for x in (data.get("usefulPhrases") or [])][:12],
        "model": llm.last_model,
    }
    if not out["question"]:
        raise ValueError("AI không sinh được đề, vui lòng thử lại.")
    if task == "task1":
        raw = data.get("chart") if isinstance(data.get("chart"), dict) else {}
        out["chart"] = wd.clean(chart_type, raw, plan) if diagram else _clean_chart(raw)
        out["keyFeatures"] = [str(x) for x in (data.get("keyFeatures") or [])][:5]
        out = _check_task1(llm, out)
    else:
        out["essayType"] = data.get("essayType") if data.get("essayType") in ESSAY_TYPES else etype
        out["ideas"] = [str(x) for x in (data.get("ideas") or [])][:8]
    return out


# ─── Chấm 1 câu ──────────────────────────────────────────────────────────────

def chart_to_text(chart: Optional[dict]) -> str:
    if not chart:
        return ""
    if chart.get("type") in wd.DIAGRAM_TYPES:
        return wd.to_text(chart)
    if chart.get("type") == "mixed":
        return "\n".join(f"Chart {i + 1}: " + chart_to_text(c) for i, c in enumerate(chart.get("charts") or []))
    lines = [f"{chart.get('type', '')} chart: {chart.get('title', '')} (unit: {chart.get('unit', '')})"]
    labels = chart.get("labels") or []
    for s in chart.get("series") or []:
        pairs = ", ".join(f"{l}={v:g}" for l, v in zip(labels, s.get("values") or []))
        lines.append(f"- {s.get('name') or 'value'}: {pairs}")
    return "\n".join(lines)


# Band của 1 câu KHÔNG để model tự "cảm" (mỗi lần một khác, chênh 6.0–7.0 với câu gần
# như y hệt). Model chỉ chấm 3 tiêu chí theo thang cố định + liệt kê lỗi thật; band được
# tính bằng công thức dưới đây. Gợi ý văn phong ("suggestions") tách riêng, KHÔNG trừ điểm.
RUBRIC_KEYS = ("accuracy", "taskFit", "range")


RUBRIC_MAX = {"accuracy": 2, "taskFit": 2, "range": 4}
# Tăng khi đổi thang chấm: kết quả cũ (thang khác) không được dùng lại cho câu nộp lại.
RUBRIC_VERSION = 2
MAX_ERROR_PENALTY = 1.5


def sentence_band(checks: dict, errors: list) -> float:
    """3 + 0.5×(accuracy + taskFit) + range, trừ lỗi (nhỏ −0.5, nặng −1, tổng trừ tối đa 1.5
    vì lỗi đã kéo accuracy/range xuống — không để một câu nhiều lỗi nhỏ tụt về 2.0).
    Đúng & làm đúng việc (2,2) thì band do range quyết định: câu đúng nhưng phổ thông/
    học thuộc (range 1) → 6.0; tốt (2) → 7.0; rất tốt (3) → 8.0; xuất sắc (4) → 9.0."""
    band = 3.0 + 0.5 * (checks.get("accuracy", 0) + checks.get("taskFit", 0)) + checks.get("range", 0)
    penalty = sum(1.0 if e.get("severity") == "major" else 0.5 for e in errors)
    band -= min(MAX_ERROR_PENALTY, penalty)
    return ielts._clamp_band(max(2.0, band))


def _rubric_text(is_t1: bool) -> str:
    return f"""Score the sentence on 3 criteria (use these exact definitions):
- "accuracy": is the content correct and complete for this step? 2 = fully accurate{" (matches the chart data; sensible approximations such as 'around 90%' for 88% or 'just over a quarter' for 26% ARE accurate)" if is_t1 else ""}; 1 = a minor inaccuracy or omission; 0 = wrong, off-topic or unfinished.
- "taskFit": does the sentence do the job described in CURRENT STEP? 2 = clearly yes; 1 = partly (e.g. paraphrase stays very close to the task wording, overview includes specific numbers or misses the main features, thesis is vague); 0 = no.
- "range" (0-4): lexical and grammatical range AS A REAL IELTS EXAMINER SEES IT. Calibrate carefully — most sentences by intermediate learners are 1 or 2:
  4 = exceptional (band 9): precise, natural, less common vocabulary AND flexible complex structure, effortless, nothing to improve. Extremely rare.
  3 = very good (band 8): skilful, precise word choice (e.g. accurate collocations like "accounted for the lion's share", "a marginal decline") with a well-controlled complex structure, fully natural.
  2 = good (band 7): some less common vocabulary used appropriately OR an effective complex structure, still with some ordinary or slightly awkward phrasing.
  1 = adequate (band 6): correct and clear but ordinary — common words, simple structure, a paraphrase that mostly swaps synonyms for the task wording, or a memorised template.
  0 = limited (band 5 or below): very basic, repetitive or hard to follow.
Memorised openers and fillers ("it is obvious/clear/immediately apparent that", "the given chart demonstrates/illustrates", "namely", "as can be seen") do NOT count as range — judge only the rest of the sentence. Rare words used imprecisely or stacked for decoration LOWER range.
Common, correct academic choices (show/illustrate/compare/depict, use/utilise, percentage/proportion/share) are acceptable and must never be marked as errors — but they also do not earn range above 1 on their own."""


def grade_sentence(llm: LLM, prompt: dict, step: dict, sentence: str, previous: list[str],
                   last_attempt: Optional[dict] = None) -> dict:
    task = prompt.get("task")
    is_t1 = task == "task1"
    chart_txt = chart_to_text(prompt.get("chart")) if is_t1 else ""
    prev_txt = "\n".join(f"- {p}" for p in previous if p) or "(none yet)"

    last_txt = ""
    if last_attempt:
        lr = last_attempt.get("result") or {}
        flagged = "; ".join(f"'{e.get('error')}' → '{e.get('fix')}'" for e in lr.get("errors") or []) or "none"
        last_txt = f"""
=== THE STUDENT'S PREVIOUS ATTEMPT AT THIS STEP (for consistency) ===
Sentence: {last_attempt.get("text")}
Errors you flagged then: {flagged}
Be CONSISTENT: wording you accepted last time must not become an error now unless it is objectively wrong in the new sentence.
Fill "changeNote" (VIETNAMESE, 1-2 sentences): what the student changed compared with the previous attempt and whether it made the sentence better, worse or the same, and why.
"""

    user = f"""You are a fair, consistent IELTS Writing examiner helping a Vietnamese learner.
The student is practising ONE sentence at a time for IELTS Academic Writing {"Task 1" if is_t1 else "Task 2"}.

=== TASK ===
{prompt.get("question", "")}
{f"=== CHART DATA (ground truth) ==={chr(10)}{chart_txt}" if chart_txt else ""}
{wd.GRADING_FOCUS.get((prompt.get("chart") or {}).get("type"), "") if is_t1 else ""}

=== CURRENT STEP ===
{step.get("label")}: {step.get("instruction")}

=== SENTENCES THE STUDENT ALREADY WROTE FOR EARLIER STEPS (context only, do not grade) ===
{prev_txt}
{last_txt}
=== STUDENT SENTENCE TO GRADE ===
{sentence}

{_rubric_text(is_t1)}

Then list:
- "errors": ONLY mistakes a strict examiner would penalise: grammar, spelling, articles, agreement, wrong word, an unnatural or non-native collocation a native writer would not use (e.g. "reached the highest figure in most of the causes", "gained the contrast data"), wrong meaning, data that contradicts the chart, missing required content. Read every phrase carefully: do not miss awkward phrasing just because the grammar is correct. A word that is correct and natural but which you would personally phrase differently is NOT an error; neither is a sensible rounded number. Empty array if none.
  - "error": exact substring copied character-by-character from the student sentence (1-8 words)
  - "fix": corrected replacement; "type": "grammar" | "vocab" | "coherence" | "task"
  - "severity": "minor" (does not block understanding) or "major" (changes meaning, wrong data, or a basic grammar error)
  - "explain": VIETNAMESE, say concretely why it is wrong
- "suggestions": 0-2 optional style improvements (NOT errors, do not affect the score): {{"original": exact substring of 1-8 words, "better": "...", "explain": VIETNAMESE}}. Only suggest something clearly better, not a mere synonym swap.
- "corrected": the student sentence with ONLY the errors fixed (identical to the student sentence if there are no errors).
- "upgraded": a model answer for this step at band 7.5-8: natural, precise and concise like a real high-scoring script. Do NOT stack rare synonyms or decorative adverbs (avoid phrasing like "comparatively depict", "over the year 2020"). It must not contain anything you flagged as an error or suggestion.
- "verdict": 1-2 sentences in VIETNAMESE explaining the scores.
- "tips": 1-3 short tips in VIETNAMESE.
{'- "dataCheck": VIETNAMESE, whether numbers/trends in the sentence match the chart data ("" if it mentions no data).' if is_t1 else ""}
{'- "changeNote": see above.' if last_attempt else ""}

Return ONLY JSON:
{{"checks": {{"accuracy": 2, "taskFit": 1, "range": 1}}, "errors": [{{"error": "...", "fix": "...", "type": "grammar", "severity": "minor", "explain": "..."}}], "suggestions": [{{"original": "...", "better": "...", "explain": "..."}}], "corrected": "...", "upgraded": "...", "verdict": "...", "tips": ["..."]{', "dataCheck": "..."' if is_t1 else ""}{', "changeNote": "..."' if last_attempt else ""}}}"""

    data = llm.json([
        {"role": "system", "content": "You are an IELTS Writing examiner. Return ONLY valid JSON."},
        {"role": "user", "content": user},
    ], temperature=0.0, max_tokens=1800)

    checks_in = data.get("checks") if isinstance(data.get("checks"), dict) else {}
    checks = {}
    for k in RUBRIC_KEYS:
        try:
            checks[k] = max(0, min(RUBRIC_MAX[k], int(round(float(checks_in.get(k, 0))))))
        except (TypeError, ValueError):
            checks[k] = 0
    errors = ielts.locate_corrections(sentence, [
        {"error": str(e.get("error") or ""), "fix": str(e.get("fix") or ""),
         "explain": str(e.get("explain") or ""), "type": str(e.get("type") or ""),
         "severity": "major" if e.get("severity") == "major" else "minor"}
        for e in (data.get("errors") or [])
        if isinstance(e, dict) and e.get("error") and str(e.get("error")).strip() != str(e.get("fix") or "").strip()
    ])
    suggestions = [
        {"original": str(x.get("original") or ""), "better": str(x.get("better") or ""), "explain": str(x.get("explain") or "")}
        for x in (data.get("suggestions") or []) if isinstance(x, dict) and x.get("better")
    ][:2]
    return {
        "band": sentence_band(checks, errors),
        "checks": checks,
        "verdict": str(data.get("verdict") or ""),
        "errors": errors,
        "suggestions": suggestions,
        "corrected": str(data.get("corrected") or ""),
        "upgraded": str(data.get("upgraded") or ""),
        "tips": [str(t) for t in (data.get("tips") or [])][:4],
        "dataCheck": str(data.get("dataCheck") or "") if is_t1 else "",
        "changeNote": str(data.get("changeNote") or "") if last_attempt else "",
        "model": llm.last_model,
        "rubric": RUBRIC_VERSION,
    }


# ─── Chấm cả bài ─────────────────────────────────────────────────────────────

def grade_essay(llm: LLM, prompt: dict, essay: str) -> dict:
    task = prompt.get("task")
    chart_txt = chart_to_text(prompt.get("chart")) if task == "task1" else ""
    result = ielts.grade_essay(llm, task, prompt.get("question", ""), chart_txt, essay)
    result["model"] = llm.last_model
    return result
