"""
Lịch ôn từ vựng chống quên (spaced repetition) — biến thể gọn của SM-2.
Hàm thuần, không đụng DB: database.review_vocab gọi schedule() rồi ghi kết quả.

Điểm: 1 Quên · 2 Khó · 3 Nhớ · 4 Dễ. Các bài trắc nghiệm/điền/ghép quy đổi đúng = 3, sai = 1.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Optional

VN_TZ = timezone(timedelta(hours=7))          # "hôm nay" tính theo giờ Việt Nam
NEW_PER_DAY = 15
EASE_START, EASE_MIN = 2.5, 1.3
MAX_INTERVAL = 365.0
RELEARN_MIN = 10                              # quên → gặp lại sau 10 phút (trong phiên)
FUZZ = 0.10                                   # lệch ±10% để các từ không dồn hạn cùng ngày

STAGES = (("new", "Mới"), ("learning", "Đang học"), ("young", "Đang nhớ"), ("mature", "Thuộc lâu"))


def vn_day(dt: datetime) -> str:
    return dt.astimezone(VN_TZ).date().isoformat()


def stage_of(interval_days: Optional[float], introduced: bool) -> str:
    if not introduced:
        return "new"
    iv = interval_days or 0
    return "learning" if iv < 7 else "young" if iv < 21 else "mature"


def _fuzz(days: float, rng: random.Random) -> float:
    if days <= 3:                             # khoảng ngắn thì giữ nguyên cho dễ đoán
        return days
    return days * (1 + rng.uniform(-FUZZ, FUZZ))


def _next(interval: float, ease: float, introduced: bool, grade: int) -> tuple[float, float, int, bool]:
    """(interval mới tính bằng ngày, ease mới, lapses cộng thêm, có phải 'gặp lại sau 10 phút')."""
    if not introduced or interval <= 0:
        if grade == 1:
            return 0.0, ease, 0, True
        return (3.0 if grade == 4 else 1.0), ease, 0, False
    if grade == 1:
        return 1.0, max(EASE_MIN, ease - 0.2), 1, True
    if grade == 2:
        return max(1.0, interval * 1.2), max(EASE_MIN, ease - 0.15), 0, False
    if grade == 3:
        return interval * ease, ease, 0, False
    return interval * ease * 1.3, ease + 0.15, 0, False


def schedule(state: dict, grade: int, now: Optional[datetime] = None,
             rng: Optional[random.Random] = None) -> dict:
    """state: {interval_days, ease, lapses, introduced_at, last_reviewed_at}. Trả state mới + due_at.

    Chống học dồn: từ đã được chấm hôm nay rồi thì trả lời ĐÚNG lần nữa (ở dạng bài khác)
    không đẩy lịch xa thêm; trả lời SAI vẫn kéo lịch về gần."""
    now = now or datetime.now(timezone.utc)
    rng = rng or random.Random()
    grade = min(4, max(1, int(grade)))
    interval = float(state.get("interval_days") or 0)
    ease = float(state.get("ease") or EASE_START)
    lapses = int(state.get("lapses") or 0)
    introduced = state.get("introduced_at") is not None
    last = state.get("last_reviewed_at")
    out = {"interval_days": interval, "ease": ease, "lapses": lapses,
           "introduced_at": state.get("introduced_at") or now, "due_at": state.get("due_at"),
           "last_reviewed_at": now}

    if introduced and last is not None and vn_day(last) == vn_day(now):
        if grade >= 2:
            due = state.get("due_at")
            if due is not None and due <= now + timedelta(minutes=RELEARN_MIN + 5):
                # vừa "Quên" lúc trước, giờ nhớ lại → hẹn ngày mai, không để hiện lại mãi trong ngày
                out["due_at"] = now + timedelta(days=max(1.0, interval))
                out["interval_days"] = max(1.0, interval)
            return out                        # đã ôn hôm nay — không cộng dồn
        out["interval_days"] = min(interval, 1.0)
        out["ease"] = max(EASE_MIN, ease - 0.2)
        out["due_at"] = now + timedelta(minutes=RELEARN_MIN)
        return out

    iv, ease2, lap, soon = _next(interval, ease, introduced, grade)
    due = state.get("due_at")
    if introduced and grade >= 2 and due is not None and due > now and last is not None:
        # ôn SỚM (chưa đến hạn, vd. luyện cả hàng ôn): khoảng cách chỉ tăng theo số ngày thật đã
        # trôi qua, hạn cũ chỉ lùi đúng phần tăng thêm — ôn dồn mỗi ngày không đẩy hạn đi xa; hệ số dễ giữ nguyên
        elapsed = max(0.0, (now - last).total_seconds() / 86400)
        mult = {2: 1.2, 3: ease, 4: ease * 1.3}[grade]
        iv = min(MAX_INTERVAL, max(interval, min(iv, elapsed * mult)))
        out.update(interval_days=round(iv, 2), ease=round(ease, 3), lapses=lapses)
        out["due_at"] = due + timedelta(days=iv - interval)       # chỉ lùi hạn đúng phần khoảng cách tăng thêm
        return out
    iv = min(MAX_INTERVAL, _fuzz(iv, rng)) if iv else 0.0
    out.update(interval_days=round(iv, 2), ease=round(ease2, 3), lapses=lapses + lap)
    out["due_at"] = now + (timedelta(minutes=RELEARN_MIN) if soon else timedelta(days=iv))
    return out


def preview(state: dict) -> dict:
    """Khoảng cách sẽ có cho mỗi điểm (không lệch ngẫu nhiên) — in lên nút Flashcard."""
    interval = float(state.get("interval_days") or 0)
    ease = float(state.get("ease") or EASE_START)
    introduced = state.get("introduced_at") is not None
    out = {}
    for g in (1, 2, 3, 4):
        iv, _e, _l, soon = _next(interval, ease, introduced, g)
        out[g] = {"minutes": RELEARN_MIN} if soon else {"days": round(min(MAX_INTERVAL, iv), 1)}
    return out
