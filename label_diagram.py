"""Sơ đồ dán nhãn (Diagram labelling) dùng chung cho Reading và Listening.

Đề thật vẽ một thiết bị / công trình / cấu tạo (vd. máy lọc nước, tháp làm mát, mặt cắt
một ngôi nhà) với các mũi tên chỉ vào từng bộ phận; vài nhãn bỏ trống, đánh số câu.
Ở đây AI mô tả sơ đồ dạng lưới: mỗi bộ phận nằm ở một ô (hàng, cột) với một hình
cơ bản, nối nhau bằng đường/mũi tên. CODE kiểm tra và chuẩn hoá; frontend vẽ SVG
(components/LabelDiagram.jsx).
"""
from __future__ import annotations

import re

SHAPES = ("box", "round", "circle", "tank", "triangle", "pipe", "panel", "cloud")
MAX_ROWS, MAX_COLS = 4, 4
GAP = "______"

# Đặc tả JSON đưa vào prompt — mỗi phần là 1 bộ phận của sơ đồ
PARTS_SPEC = """"parts": a list of 6-9 parts of ONE device, machine, building or natural structure, laid out on a grid
   of at most 4 rows x 4 columns like a real IELTS diagram (top row = top of the object). Each part:
   {"label": "short name (1-4 words), or the same with ONE gap ______ replacing the word(s) asked",
    "r": row 0-3, "c": column 0-3, "shape": one of box|round|circle|tank|triangle|pipe|panel|cloud}
   Labels are NAMES of physical parts (e.g. "glass lid", "copper pipe", "water tank"), never descriptions,
   numbers or sentences. At least 3 parts are fully labelled (no gap) so the drawing is readable.
   No two parts share the same cell. "links": pairs of part indexes [from, to] for parts that are connected
   (pipes, wires, flow of air/water/heat) — the drawing shows an arrow from -> to. 4-8 links."""


def clean(raw_parts, raw_links) -> tuple[list, list, int, int]:
    """→ (parts, links, rows, cols). parts = [{label, r, c, shape}] đã dồn lưới, bỏ ô trùng."""
    parts, used = [], set()
    for p in raw_parts or []:
        if not isinstance(p, dict):
            continue
        label = re.sub(r"\s+", " ", re.sub(r"_{2,}", GAP, str(p.get("label") or p.get("text") or ""))).strip()
        try:
            r, c = int(p.get("r")), int(p.get("c"))
        except (TypeError, ValueError):
            continue
        if not label or not (0 <= r < MAX_ROWS and 0 <= c < MAX_COLS) or (r, c) in used:
            continue
        shape = str(p.get("shape") or "box").strip().lower()
        used.add((r, c))
        parts.append({"label": label[:60], "r": r, "c": c, "shape": shape if shape in SHAPES else "box", "src": p})
    # dồn hàng/cột trống để sơ đồ gọn
    rows = sorted({p["r"] for p in parts}); cols = sorted({p["c"] for p in parts})
    for p in parts:
        p["r"], p["c"] = rows.index(p["r"]), cols.index(p["c"])
    idx = {id(p["src"]): i for i, p in enumerate(parts)}
    links = []
    raw_list = [p for p in raw_parts or [] if isinstance(p, dict)]
    for ln in raw_links or []:
        try:
            a, b = int(ln[0]), int(ln[1])
            a, b = idx.get(id(raw_list[a])), idx.get(id(raw_list[b]))
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if a is not None and b is not None and a != b and [a, b] not in links:
            links.append([a, b])
    return parts, links[:12], len(rows), len(cols)


def to_text(title: str, parts: list, links: list) -> str:
    """Mô tả chữ của sơ đồ cho AI kiểm tra (vai thí sinh)."""
    out = [f"DIAGRAM: {title}"]
    for i, p in enumerate(parts):
        out.append(f"  part {i} (row {p['r']}, column {p['c']}, {p['shape']}): {p['label']}")
    if links:
        out.append("  connections: " + ", ".join(f"{a}->{b}" for a, b in links))
    return "\n".join(out)
