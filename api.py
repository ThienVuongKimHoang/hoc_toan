"""
FastAPI server: nhận upload PDF → trích xuất câu hỏi qua GROQ Vision → stream tiến trình SSE.

Chạy: uvicorn api:app --reload --port 8000
"""

import asyncio
import copy
import json
import os
import secrets
import sys
import tempfile
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import AsyncGenerator, Iterable, Optional

import fitz
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from groq import Groq
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from datetime import datetime, timedelta, timezone as _tz
import random as _random
import string as _string

SRC_DIR = Path(__file__).parent / "src"
sys.path.insert(0, str(SRC_DIR))

from extract_questions import (  # noqa: E402
    SECTION_POINTS,
    apply_choice_figures,
    apply_sub_figures,
    auto_detect_section_counts,
    build_section_context,
    derive_section_counts,
    extract_embedded_images,
    extract_math_answers_from_page,
    extract_page,
    find_answer_key_page,
    load_api_keys,
    repair_truncated_json,
    sanitize_json_escapes,
    scan_pdf_layout,
    scan_question_starts,
)
from extract_english import (  # noqa: E402
    detect_exam_subject,
    run_english,
)

IMAGES_DIR = SRC_DIR / "output" / "images"
FRONTEND_DIST = Path(__file__).parent / "frontend" / "dist"

import database as db
import geo3d as geo3d_ai
import ielts_grading as ielts
import image_convert
import markdown_exam
import listening_grading as listening
import speaking_grading as speaking
import vocab_ai
import writing_practice
import sentence_practice
import dictation_practice
import wave
import speaking_practice
import speaking_reflex
import pronunciation_practice
import pron_engine
import reading_practice
import listening_practice
import vocab_context
import threading
import traceback
from starlette.concurrency import run_in_threadpool

# task_id → {"status": pending|running|done|error, "progress": [...], "result": ..., "error": ...}
TASKS: dict[str, dict] = {}

# job_id → {"userId", "status": running|done|error, "progress", "message", "testId", "error", "created"}
# Tạo 1 đề Listening mất 2–3 phút (AI + giọng đọc) nên chạy nền, client hỏi tiến độ.
LISTENING_JOBS: dict[str, dict] = {}
# Tạo bài Reading (nhất là đề đủ 3 passage) mất 1–3 phút → cũng chạy nền như Listening.
# Cùng dạng {"userId", "status", "progress", "message", "passageId", "error", "created"}.
READING_JOBS: dict[str, dict] = {}

# Cache trong RAM các IP bị cấm, nạp lại khi khởi động + mỗi lần super_admin ban/unban
BANNED_IPS: set[str] = set()

# Mặc định ẩn Swagger/ReDoc/OpenAPI schema (không lộ danh sách endpoint cho người ngoài).
# Bật lại khi cần xem docs lúc dev: export ENABLE_API_DOCS=1
_ENABLE_DOCS = os.getenv("ENABLE_API_DOCS", "").lower() in ("1", "true", "yes")
app = FastAPI(
    title="Hoc Toan API",
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url="/redoc" if _ENABLE_DOCS else None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _client_ip(request: Request) -> str:
    """Lấy IP thật của client.
    X-Real-IP được Nginx ghi đè bằng $remote_addr (client không thể giả mạo) nên ưu
    tiên dùng header này. X-Forwarded-For thì Nginx chỉ NỐI THÊM IP thật vào cuối
    ($proxy_add_x_forwarded_for) — phần tử đầu tiên do client tự gửi lên vẫn có thể
    bị giả mạo tuỳ ý, nên KHÔNG được dùng để định danh IP (từng bị lợi dụng để bypass
    khoá đăng nhập sai nhiều lần và chặn IP cấm)."""
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip.strip()
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


@app.middleware("http")
async def _block_banned_ips(request: Request, call_next):
    if _client_ip(request) in BANNED_IPS:
        return JSONResponse({"error": "Địa chỉ IP của bạn đã bị cấm truy cập."}, status_code=403)
    return await call_next(request)


@app.exception_handler(HTTPException)
async def _http_exception_handler(request: Request, exc: HTTPException):
    """Giữ đúng format lỗi hiện tại của app ({"error": ...}) thay vì {"detail": ...}
    mặc định của FastAPI, để các đoạn frontend đọc err.error không cần đổi."""
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


# ── Xác thực: session token thay cho teacherId/studentId/viewerId client tự khai ──

SESSION_TTL_DAYS = 30


async def get_current_user(request: Request) -> Optional[dict]:
    """Người gọi đã đăng nhập (nếu có) — suy ra từ header Authorization: Bearer <token>.
    Trả None nếu không có/token sai/hết hạn — dùng cho route vẫn cho phép ẩn danh."""
    auth = request.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    return db.get_session_user(auth[7:].strip())


async def require_auth(user: Optional[dict] = Depends(get_current_user)) -> dict:
    """Bắt buộc đã đăng nhập — 401 nếu thiếu/hết hạn token."""
    if not user:
        raise HTTPException(401, "Chưa đăng nhập hoặc phiên đã hết hạn.")
    return user


async def require_admin(user: dict = Depends(require_auth)) -> dict:
    if user.get("role") not in ("admin", "super_admin"):
        raise HTTPException(403, "Không có quyền truy cập.")
    return user


async def require_teacher(user: dict = Depends(require_auth)) -> dict:
    if user.get("role") not in ("giao_vien", "admin", "super_admin"):
        raise HTTPException(403, "Chỉ Giáo viên, Admin và Super Admin mới có quyền này.")
    return user


async def require_super_admin(user: dict = Depends(require_auth)) -> dict:
    if user.get("role") != "super_admin":
        raise HTTPException(403, "Chỉ super_admin mới có quyền này.")
    return user


# Bộ luyện IELTS (Từ vựng · Writing · Reading) đang thử nghiệm riêng tư cho vài tài khoản.
# Một danh sách chung: từ lưu khi đọc/viết nằm trong kho từ vựng nên ai có Reading/Writing
# cũng phải vào được trang Từ vựng. Giữ đồng bộ với IELTS_BETA_USER_IDS ở frontend/src/auth/mockUsers.js.
IELTS_BETA_USER_IDS = {"1782551719452", "1789204085317"}


async def require_ielts_beta_user(user: dict = Depends(require_auth)) -> dict:
    """Chặn ở tầng API (không chỉ ẩn menu) để không thể bypass bằng gọi thẳng /api
    hoặc gõ #tools/... trên URL."""
    if str(user.get("id")) not in IELTS_BETA_USER_IDS:
        raise HTTPException(403, "Tính năng đang trong giai đoạn thử nghiệm riêng tư.")
    return user


# Tên cũ — các route hiện có vẫn dùng
require_vocab_beta_user = require_ielts_beta_user
require_writing_beta_user = require_ielts_beta_user


@app.get("/api/security/check-ip")
async def security_check_ip():
    """Nginx gọi endpoint này qua auth_request để hỏi IP hiện tại có bị cấm không.
    Middleware _block_banned_ips đã trả 403 cho IP bị cấm trước khi tới đây,
    nên handler này chỉ chạy khi IP không bị cấm → luôn trả 200."""
    return {"ok": True}


# ─── Kênh realtime (SSE): đẩy thay đổi tới tab đang mở, user không phải F5 ───
#
# Giống TASKS / BANNED_IPS / ATTEMPT_TICKETS, toàn bộ state dưới đây nằm trong RAM
# của MỘT process. Backend hiện chạy đúng 1 worker (Dockerfile: uvicorn không có
# --workers). Thêm --workers hay nhân bản container sẽ làm MẤT SỰ KIỆN ÂM THẦM —
# không có lỗi nào được ném ra, user chỉ đơn giản là không nhận được cập nhật.

# user_id → các hàng đợi đang mở (mỗi tab một hàng đợi)
STREAMS: dict[str, set[asyncio.Queue]] = defaultdict(set)

# Vé dùng MỘT LẦN để mở /api/events. EventSource của trình duyệt không gửi được
# header Authorization, mà nhét thẳng session token vào query string thì token rơi
# vào access log của nginx — nên đổi token lấy vé ngắn hạn qua một request có xác thực.
EVENT_TICKETS: dict[str, dict] = {}
EVENT_TICKET_TTL     = 60    # giây, chỉ đủ để mở EventSource ngay sau khi xin vé
EVENT_QUEUE_MAX      = 50    # hàng đợi đầy = client treo → gộp lại thành một lệnh resync
EVENT_HEARTBEAT      = 25    # giây; PHẢI nhỏ hơn proxy_read_timeout 300s của cả hai tầng nginx
MAX_STREAMS_PER_USER = 10    # chặn một tài khoản mở vô hạn kết nối


def _purge_event_tickets() -> None:
    now = datetime.now(_tz.utc).timestamp()
    for key in [k for k, v in EVENT_TICKETS.items() if v.get("exp", 0) < now]:
        EVENT_TICKETS.pop(key, None)


def publish(user_ids: Iterable, event: dict) -> None:
    """Đẩy một sự kiện tới mọi tab đang mở của những user được chỉ định.

    Payload chỉ là GỢI Ý INVALIDATE ("có gì đó đổi ở lớp X"), không phải dữ liệu.
    Client nhận hint rồi gọi lại đúng API sẵn có của trang — nhờ vậy không phải
    đồng bộ shape dữ liệu giữa server và client ở hai nơi.

    KHÔNG BAO GIỜ ném lỗi: realtime hỏng thì request chính vẫn phải thành công.
    """
    try:
        payload = {**event, "ts": int(time.time() * 1000)}
        seen: set[str] = set()
        for uid in user_ids:
            uid = str(uid)
            if not uid or uid in seen:
                continue
            seen.add(uid)
            for q in list(STREAMS.get(uid, ())):
                try:
                    q.put_nowait(payload)
                except asyncio.QueueFull:
                    # Client nhận không kịp → xả sạch hàng đợi, thay bằng đúng một
                    # lệnh quét lại toàn bộ. Không để hàng đợi phình vô hạn.
                    try:
                        while True:
                            q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                    try:
                        q.put_nowait({"type": "resync", "ts": payload["ts"]})
                    except Exception:
                        pass
                except Exception:
                    pass
    except Exception:
        pass


def broadcast(event: dict) -> None:
    """Đẩy sự kiện tới TẤT CẢ tab đang mở — dùng cho nội dung công khai (site-content)."""
    publish(list(STREAMS.keys()), event)


def _notify(n: dict) -> None:
    """Ghi thông báo vào DB rồi báo ngay cho tab của người nhận.
    Dùng thay cho db.add_notif() ở mọi chỗ, để không sót điểm phát sự kiện."""
    db.add_notif(n)
    publish([n.get("targetUserId")], {"type": "notif.new"})


async def _event_stream(user_id: str, q: asyncio.Queue) -> AsyncGenerator[str, None]:
    """Vòng lặp này TUYỆT ĐỐI không được chạm database: các route khác đang gọi
    psycopg2 blocking thẳng trên event loop, nên một truy vấn chậm ở đây sẽ làm
    đứng đồng thời MỌI stream đang mở."""
    try:
        yield ": connected\n\n"
        while True:
            try:
                evt = await asyncio.wait_for(q.get(), timeout=EVENT_HEARTBEAT)
                yield f"data: {json.dumps(evt)}\n\n"
            except asyncio.TimeoutError:
                # Giữ nhịp. Thiếu nó, nginx cắt kết nối sau 300s im lặng.
                # Phải là message thật, KHÔNG dùng comment SSE (": ping"): EventSource
                # nuốt comment nên watchdog phía client không được gia hạn và cứ 60s
                # lại nối lại + bắt mọi trang tải lại dữ liệu.
                yield 'data: {"type": "ping"}\n\n'
    finally:
        streams = STREAMS.get(user_id)
        if streams is not None:
            streams.discard(q)
            if not streams:
                STREAMS.pop(user_id, None)


@app.post("/api/events/ticket")
async def create_event_ticket(caller: dict = Depends(require_auth)):
    """Đổi session token lấy vé ngắn hạn, dùng một lần, để mở /api/events."""
    _purge_event_tickets()
    ticket = secrets.token_urlsafe(32)
    EVENT_TICKETS[ticket] = {
        "userId": str(caller["id"]),
        "exp": datetime.now(_tz.utc).timestamp() + EVENT_TICKET_TTL,
    }
    return {"ticket": ticket, "expiresIn": EVENT_TICKET_TTL}


@app.get("/api/events")
async def events(ticket: str = ""):
    """Server-Sent Events: mọi thay đổi liên quan tới user đang đăng nhập."""
    info = EVENT_TICKETS.pop(ticket, None)          # vé dùng một lần
    if not info or info["exp"] < datetime.now(_tz.utc).timestamp():
        raise HTTPException(401, "Vé không hợp lệ hoặc đã hết hạn.")

    user_id = info["userId"]
    if len(STREAMS.get(user_id, ())) >= MAX_STREAMS_PER_USER:
        raise HTTPException(429, "Quá nhiều kết nối realtime đang mở.")

    q: asyncio.Queue = asyncio.Queue(maxsize=EVENT_QUEUE_MAX)
    STREAMS[user_id].add(q)
    return StreamingResponse(
        _event_stream(user_id, q),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


_SWEEP_INTERVAL = 600      # 10 phút


async def _sweeper_loop():
    """Dọn state in-memory hết hạn. TASKS trước đây không bao giờ được dọn nên rò rỉ
    theo từng lần trích xuất PDF (mỗi task giữ nguyên cả đề đã trích trong RAM)."""
    while True:
        await asyncio.sleep(_SWEEP_INTERVAL)
        try:
            _purge_event_tickets()
            _purge_attempt_tickets()
            cutoff = time.time() - 2 * 3600
            for tid in [
                k for k, v in TASKS.items()
                if v.get("status") in ("done", "error") and v.get("created", 0) < cutoff
            ]:
                TASKS.pop(tid, None)
            for jid in [k for k, v in LISTENING_JOBS.items()
                        if v.get("status") != "running" and v.get("created", 0) < cutoff]:
                LISTENING_JOBS.pop(jid, None)
            for jid in [k for k, v in READING_JOBS.items()
                        if v.get("status") != "running" and v.get("created", 0) < cutoff]:
                READING_JOBS.pop(jid, None)
        except Exception:
            pass


@app.on_event("startup")
async def _startup():
    db.init_db()
    BANNED_IPS.update(ip["ip"] for ip in db.list_banned_ips())
    _migrate_split_multisubject_classes()
    asyncio.create_task(_report_scanner_loop())
    asyncio.create_task(_sweeper_loop())


_CLASSIFY_BATCH = 15   # câu mỗi lần gọi Groq

def _classify_inplace(groq_client, questions: list, task: dict, subject: str = "toan") -> None:
    """Phân loại topic + difficulty cho toàn bộ questions (sửa in-place). Non-fatal.
    Đề trích từ PDF mặc định là cấp THPT."""
    topic_list, subject_name = _topic_list_for(subject, "thpt")
    total = len(questions)
    done  = 0
    for batch_start in range(0, total, _CLASSIFY_BATCH):
        batch = questions[batch_start: batch_start + _CLASSIFY_BATCH]
        try:
            lines = []
            for i, q in enumerate(batch):
                text = (q.get("question_text") or "").strip()[:250]
                lines.append(f"{i+1}. {text}")
            q_str     = "\n".join(lines)
            topics_str = "\n".join(f"- {t}" for t in topic_list)
            prompt = (
                f"Phân loại {len(batch)} câu hỏi {subject_name} THPT theo 4 mức độ nhận thức của Bộ GD&ĐT Việt Nam. "
                f"Trả về JSON array có đúng {len(batch)} phần tử, không giải thích.\n\n"
                f"Câu hỏi:\n{q_str}\n\n"
                f"Chủ đề hợp lệ:\n{topics_str}\n\n"
                f"Mức độ (chọn đúng tên):\n"
                f"- Nhận biết: nhớ công thức, định nghĩa, nhận diện khái niệm\n"
                f"- Thông hiểu: hiểu bản chất, áp dụng trực tiếp công thức\n"
                f"- Vận dụng: kết hợp nhiều kiến thức để giải\n"
                f"- Vận dụng cao: bài toán mới, nhiều bước suy luận, cần tư duy sâu\n\n"
                f'JSON: [{{"topic_label":"...","level_label":"..."}},...]'
            )
            resp = groq_client.chat.completions.create(
                model="openai/gpt-oss-20b",  # llama-3.1-8b-instant bị Groq khai tử
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=len(batch) * 25 + 50,
            )
            raw    = resp.choices[0].message.content.strip()
            raw    = raw.strip("```json").strip("```").strip()
            labels = json.loads(raw)
            if isinstance(labels, list):
                for q, lbl in zip(batch, labels):
                    if isinstance(lbl, dict):
                        q["topic_label"] = lbl.get("topic_label") or None
                        q["level_label"] = lbl.get("level_label") or None
        except Exception:
            pass   # phân loại thất bại → để trống, không ảnh hưởng kết quả
        done += len(batch)
        task["progress"].append({"type": "classifying", "done": done, "total": total})


def _question_richness(q: dict) -> int:
    """Điểm 'độ đầy đủ' của một câu hỏi để chọn bản tốt nhất khi trùng (section, số câu)."""
    score = len((q.get("question_text") or "").strip())
    for v in (q.get("choices") or {}).values():
        score += len((v or "").strip())
    score += 20 * len(q.get("sub_questions") or [])
    return score


def _section_answer_type(sec_data: dict) -> str:
    """Loại đáp án của một phần: 'multiple_choice' | 'true_false' | 'short_answer' | 'essay'.

    Ưu tiên field 'type'; nếu không rõ (đề không theo tên PHẦN I/II/III) thì suy ra từ
    HÌNH DẠNG câu hỏi: có sub_questions → Đúng/Sai; có choices → trắc nghiệm; còn lại → trả lời ngắn.
    """
    stype = sec_data.get("type")
    if stype in ("multiple_choice", "true_false", "short_answer", "essay"):
        return stype
    qs = sec_data.get("questions") or []
    if any(q.get("sub_questions") for q in qs):
        return "true_false"
    if any(q.get("choices") for q in qs):
        return "multiple_choice"
    return "short_answer"


def _all_questions_answered(result: dict, answers: dict) -> bool:
    """True nếu MỌI câu đã trích đều có đáp án tương ứng trong `answers`.

    Không giả định cấu trúc/số câu: đề thuần trắc nghiệm (chỉ PHẦN I) hay đủ 3 phần đều đúng.
    Phần rỗng (không có câu) tự thỏa mãn.
    """
    for sec_data in result.get("sections", {}).values():
        atype = _section_answer_type(sec_data)
        if atype == "essay":
            continue  # tự luận chấm tay, không có đáp án tự động
        amap = answers.get(atype) or {}
        for q in sec_data.get("questions", []):
            if q.get("question_number") not in amap:
                return False
    return True


def _apply_math_answer_key(result: dict, answers: dict) -> int:
    """Ghi đè đáp án chính thức (từ trang ĐÁP ÁN) vào câu hỏi. Trả về số câu được điền.

    answers: {"multiple_choice": {num: "A"}, "true_false": {num: {"a": bool,...}},
              "short_answer": {num: "val"}} — keyed theo LOẠI phần (khớp field "type").
    """
    filled = 0
    for sec_data in result.get("sections", {}).values():
        atype = _section_answer_type(sec_data)
        if atype == "essay":
            continue  # tự luận chấm tay, không ghi đè đáp án tự động
        amap = answers.get(atype)
        if not amap:
            continue
        for q in sec_data.get("questions", []):
            num = q.get("question_number")
            if num not in amap:
                continue
            val = amap[num]
            if atype == "true_false":
                changed = False
                for sub in q.get("sub_questions") or []:
                    lbl = str(sub.get("label", "")).strip().lower()
                    if lbl in val:
                        sub["correct_answer"] = val[lbl]
                        changed = True
                if changed:
                    filled += 1
            else:
                q["answer"] = val
                filled += 1
    return filled


def _run_extraction(task_id: str, pdf_path: Path, original_name: str = "", exam_subject: str = "toan") -> None:
    """Chạy trong thread pool; cập nhật TASKS[task_id] theo thời gian thực.
    `exam_subject` (toan|ly|hoa…) do GV chọn khi tạo — quyết định bộ nhãn khi auto-phân loại;
    khác với `subject` phát hiện từ nội dung PDF (math|english) dùng để chọn pipeline trích xuất."""
    task = TASKS[task_id]
    task["status"] = "running"
    task["subject"] = exam_subject
    source_name = original_name or pdf_path.name
    try:
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)

        keys = load_api_keys()
        client = Groq(api_key=keys[0])
        fallback_clients = [Groq(api_key=k) for k in keys[1:]]
        doc = fitz.open(str(pdf_path))

        task["progress"].append({"type": "start", "total_pages": doc.page_count,
                                  "source": source_name})

        subject = detect_exam_subject(doc)

        # ── Đề Tiếng Anh ──────────────────────────────────────────────────
        if subject == "english":
            def _eng_progress(evt):
                task["progress"].append(evt)

            result = run_english(pdf_path, client, fallback_clients, _eng_progress)
            result["source"] = source_name
            total = result.get("total_questions", 0)
            task["result"] = result
            task["status"] = "done"
            task["progress"].append({"type": "done", "total_questions": total})
            return

        # ── Đề Toán (mặc định) ────────────────────────────────────────────
        # Phát hiện phần ĐÁP ÁN (thường ở các trang cuối). Nếu có → chỉ trích câu hỏi
        # ở các trang TRƯỚC đáp án, rồi lấy đáp án chính thức từ trang đáp án (không để
        # Groq tự "giải" từng câu).
        ak_page = find_answer_key_page(doc)
        # ak_page >= 1: phải có ít nhất 1 trang câu hỏi trước phần đáp án.
        # Trang ranh giới (ak_page) thường HỖN HỢP (đuôi câu hỏi + đầu bảng đáp án),
        # nên VẪN trích câu hỏi ở trang này (prompt sẽ tự dừng ở mốc "ĐÁP ÁN"/"HẾT").
        has_answer_key = ak_page >= 1
        q_page_count = (ak_page + 1) if has_answer_key else doc.page_count

        section_header_page, section_q_start_page, page_active_sections, detected_sections = scan_pdf_layout(doc)
        q_starts = scan_question_starts(doc, section_q_start_page, section_header_page)
        text_counts = auto_detect_section_counts(doc, section_q_start_page, section_header_page)

        all_questions: list[dict] = []
        last_q_per_section: dict[str, int] = {}

        for i in range(q_page_count):
            active = page_active_sections[i]
            section_ctx = build_section_context(i, active, section_header_page, q_starts, detected_sections)
            page_images = extract_embedded_images(doc, i, IMAGES_DIR)
            content_images = [img for img in page_images if img["is_content"]]

            questions = extract_page(client, doc[i], i + 1, section_ctx,
                                     dict(last_q_per_section),
                                     page_images=content_images,
                                     fallback_clients=fallback_clients)

            for q in questions:
                fig_idx = q.pop("figure_index", 0)
                if isinstance(fig_idx, int) and 1 <= fig_idx <= len(content_images):
                    q["figure_path"] = content_images[fig_idx - 1]["path"]
                q["has_figure"] = "figure_path" in q
                apply_choice_figures(q, content_images)
                apply_sub_figures(q, content_images)
                sec = q.get("section", "")
                num = q.get("question_number", 0)
                if sec and isinstance(num, int) and num > last_q_per_section.get(sec, 0):
                    last_q_per_section[sec] = num

            all_questions.extend(questions)
            task["progress"].append({
                "type": "page_done",
                "page": i + 1,
                "total": doc.page_count,
                "questions_found": len(questions),
                "sections": active,
            })

        # Suy detected_counts TỪ CHÍNH kết quả vừa trích (không tốn thêm Vision call) —
        # xem derive_section_counts(): cap luôn >= số câu Vision thực sự đọc được, nên
        # không còn nguy cơ tự lọc bỏ oan câu hỏi đúng của chính lượt trích xuất này.
        detected_counts = derive_section_counts(all_questions, text_counts)

        # Dedup: với mỗi (section, q_num) giữ bản ĐẦY ĐỦ nhất (tránh bảng đáp án ở
        # trang ranh giới ghi đè câu hỏi thật bằng bản rỗng).
        deduped: dict = {}
        for q in all_questions:
            sec = q.get("section", "")
            num = q.get("question_number")
            if not sec or num is None:
                continue
            if detected_counts and sec in detected_counts:
                max_num = detected_counts[sec]
            else:
                max_num = SECTION_POINTS.get(sec, {}).get("count", 999)
            if not isinstance(num, int) or num < 1 or num > max_num:
                continue
            prev = deduped.get((sec, num))
            if prev is None or _question_richness(q) >= _question_richness(prev):
                deduped[(sec, num)] = q

        clean_questions = list(deduped.values())

        # Thu thập tất cả sections (kể cả ngoài SECTION_POINTS)
        found_sections = sorted(set(q.get("section", "") for q in clean_questions if q.get("section")))
        all_sections = list(SECTION_POINTS.keys())
        for sec in found_sections:
            if sec not in all_sections:
                all_sections.append(sec)

        result = {
            "source": source_name,
            "subject": "math",
            "total_questions": len(clean_questions),
            "sections": {},
        }
        for sec in all_sections:
            if detected_sections and sec in detected_sections:
                info = {k: v for k, v in detected_sections[sec].items() if k != "description"}
            else:
                info = SECTION_POINTS.get(sec, {"type": "unknown", "points_per_q": 0, "total": 0})
            qs = sorted(
                [q for q in clean_questions if q.get("section") == sec],
                key=lambda q: q.get("question_number", 0),
            )
            result["sections"][sec] = {**info, "questions": qs}

        # ── Trích đáp án từ phần ĐÁP ÁN & ghi đè vào câu hỏi ─────────────
        result["has_answer_key"] = has_answer_key
        if has_answer_key:
            # Quét các trang đáp án cho tới khi MỌI câu đã trích đều có đáp án (bảng đáp
            # án gọn thường nằm ngay đầu phần đáp án; các trang lời giải chi tiết phía sau
            # là dư thừa → dừng sớm, khỏi gọi Vision thêm). Không giả định số câu/số phần,
            # nên đề thuần trắc nghiệm hay đủ 3 phần đều xử lý đúng.
            merged = {"multiple_choice": {}, "true_false": {}, "short_answer": {}}
            has_questions = any(s.get("questions") for s in result["sections"].values())
            for i in range(ak_page, doc.page_count):
                page_ans = extract_math_answers_from_page(client, doc[i], i + 1, fallback_clients)
                for stype, amap in page_ans.items():
                    merged[stype].update(amap)
                found = sum(len(v) for v in page_ans.values())
                task["progress"].append({
                    "type": "page_done",
                    "page": i + 1,
                    "total": doc.page_count,
                    "questions_found": found,
                    "sections": ["ĐÁP ÁN"],
                    "phase": "answers",
                })
                if has_questions and _all_questions_answered(result, merged):
                    break
            result["answers_filled"] = _apply_math_answer_key(result, merged)

        # ── Auto-classify topics & difficulty ────────────────────────────
        all_qs_flat = [q for sec_data in result["sections"].values() for q in sec_data["questions"]]
        if all_qs_flat:
            task["progress"].append({"type": "classifying", "done": 0, "total": len(all_qs_flat)})
            _classify_inplace(client, all_qs_flat, task, exam_subject)

        task["result"] = result
        task["status"] = "done"
        task["progress"].append({
            "type": "done",
            "total_questions": len(clean_questions),
            "has_answer_key": result.get("has_answer_key", False),
            "answers_filled": result.get("answers_filled", 0),
        })

    except Exception as exc:
        task["status"] = "error"
        task["error"] = str(exc)
        task["progress"].append({"type": "error", "message": str(exc)})
    finally:
        pdf_path.unlink(missing_ok=True)


EXAM_IMAGE_MAX_FILES = 40
EXAM_IMAGE_MAX_BYTES = 15 * 1024 * 1024


def _run_image_extraction(task_id: str, images: list[bytes], source_name: str, exam_subject: str) -> None:
    """Dựng PDF từ ảnh rồi chạy đúng pipeline tạo đề từ PDF, để hai nguồn cho cùng một cấu trúc đề."""
    task = TASKS[task_id]
    tmp_path = None
    try:
        task["progress"].append({"type": "start", "total_pages": len(images), "source": source_name})
        pdf = image_convert.images_to_exam_pdf(images, _groq_chat_with_key_rotation, _GEN_VISION_MODEL)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(pdf)
            tmp_path = Path(tmp.name)
    except Exception as exc:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)
        message = str(exc) if isinstance(exc, image_convert.ImageConvertError) else "Không đọc được ảnh, AI có thể đang bận. Hãy thử lại sau ít phút."
        print(f"[extract-images] error: {exc}")
        task["status"] = "error"
        task["error"] = message
        task["progress"].append({"type": "error", "message": message})
        return
    _run_extraction(task_id, tmp_path, source_name, exam_subject)


@app.post("/api/extract-images")
async def extract_images(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    subject: str = Form("toan"),
    caller: dict = Depends(require_teacher),
):
    """Nhận ảnh các trang đề (đã xếp theo thứ tự trang), trích xuất nền, trả về task_id."""
    if not 1 <= len(files) <= EXAM_IMAGE_MAX_FILES:
        return JSONResponse({"error": f"Cần từ 1 đến {EXAM_IMAGE_MAX_FILES} ảnh."}, status_code=400)
    images = [await f.read() for f in files]
    if any(len(data) > EXAM_IMAGE_MAX_BYTES for data in images):
        return JSONResponse({"error": "Mỗi ảnh tối đa 15 MB."}, status_code=413)
    task_id = str(uuid.uuid4())
    TASKS[task_id] = {
        "status": "pending", "progress": [], "result": None,
        "error": None, "created": time.time(),
    }
    background_tasks.add_task(_run_image_extraction, task_id, images, files[0].filename or "de-thi", subject)
    return {"task_id": task_id}


def _save_markdown_figure(figure: dict) -> str:
    ext, data = image_convert._validate_figure(figure)
    name = f"md_{uuid.uuid4().hex}.{ext}"
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    (IMAGES_DIR / name).write_bytes(_base64.b64decode(data))
    return f"images/{name}"


@app.post("/api/exam-from-pages")
async def exam_from_pages(request: Request, caller: dict = Depends(require_teacher)):
    """Dựng đề từ nội dung các trang đã nhận dạng và sửa ở bước File Word, KHÔNG gọi AI:
    người dùng sửa thế nào thì đề đúng như thế. Trả thẳng `result` như /api/result."""
    body = await request.json()
    pages = body.get("pages")
    source = str(body.get("source") or "de-thi")[:200]
    if not isinstance(pages, list) or not 1 <= len(pages) <= EXAM_IMAGE_MAX_FILES \
            or not all(isinstance(p, dict) for p in pages):
        return JSONResponse({"error": f"Cần từ 1 đến {EXAM_IMAGE_MAX_FILES} trang."}, status_code=400)
    try:
        for page in pages:
            image_convert.validate_page_edit(page.get("markdown"), page.get("figures") or [])
        result = await asyncio.to_thread(markdown_exam.parse_exam, pages, _save_markdown_figure, source)
    except image_convert.ImageConvertError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    if not result["total_questions"]:
        return JSONResponse({"error": "Không tìm thấy câu hỏi nào. Mỗi câu cần bắt đầu bằng \"Câu 1.\", \"Câu 2.\"…"},
                            status_code=422)
    return result


@app.post("/api/extract")
async def extract(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    subject: str = Form("toan"),
):
    """Nhận PDF upload, bắt đầu trích xuất nền, trả về task_id."""
    task_id = str(uuid.uuid4())
    # "created": mốc để _sweeper_loop dọn task đã xong — mỗi task giữ nguyên cả đề
    # đã trích trong RAM, không dọn thì rò rỉ dần theo từng lần upload.
    TASKS[task_id] = {
        "status": "pending", "progress": [], "result": None,
        "error": None, "created": time.time(),
    }

    original_name = file.filename or "upload.pdf"
    content = await file.read()
    suffix = Path(original_name).suffix or ".pdf"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    tmp.write(content)
    tmp.close()

    background_tasks.add_task(_run_extraction, task_id, Path(tmp.name), original_name, subject)
    return {"task_id": task_id}


async def _sse_generator(task_id: str) -> AsyncGenerator[str, None]:
    task = TASKS.get(task_id)
    if not task:
        yield f"data: {json.dumps({'type': 'error', 'message': 'Task not found'})}\n\n"
        return

    sent = 0
    while True:
        while sent < len(task["progress"]):
            yield f"data: {json.dumps(task['progress'][sent])}\n\n"
            sent += 1
        if task["status"] in ("done", "error"):
            break
        await asyncio.sleep(0.25)


@app.get("/api/progress/{task_id}")
async def progress(task_id: str):
    """Server-Sent Events stream: tiến trình trích xuất theo trang."""
    return StreamingResponse(
        _sse_generator(task_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/result/{task_id}")
async def result(task_id: str):
    """Lấy kết quả JSON khi extraction hoàn tất."""
    task = TASKS.get(task_id)
    if not task:
        return JSONResponse({"error": "Task not found"}, status_code=404)
    if task["status"] == "error":
        return JSONResponse({"error": task["error"]}, status_code=422)
    if task["status"] != "done":
        return JSONResponse({"error": f"Task đang chạy: {task['status']}"}, status_code=202)
    return task["result"]


# ─── Chấm điểm phía server (đồng bộ với calcScore ở frontend) ────────────────

def _round2(x: float) -> float:
    return int(x * 100 + 0.5) / 100   # làm tròn nửa lên như Math.round


def _calc_score(exam: dict, answers: dict) -> float:
    answers = answers or {}
    secs = exam.get("sections") or {}
    score = 0.0

    p1 = secs.get("PHẦN I")
    if p1:
        ppq = p1.get("points_per_q") or 0.25
        for q in (p1.get("questions") or []):
            if answers.get(f"I_{q.get('question_number')}") == q.get("answer"):
                score += ppq

    p2 = secs.get("PHẦN II")
    if p2:
        ppq = p2.get("points_per_q") or 1.0
        for q in (p2.get("questions") or []):
            user = answers.get(f"II_{q.get('question_number')}") or {}
            subs = q.get("sub_questions") or []
            total = len(subs)
            n_right = sum(1 for s in subs if user.get(s.get("label")) == s.get("correct_answer"))
            pts = 0.0
            if total:
                if   n_right == total:     pts = ppq
                elif n_right == total - 1: pts = ppq * 0.5
                elif n_right == total - 2: pts = ppq * 0.25
                elif n_right == total - 3: pts = ppq * 0.1
            score += pts

    p3 = secs.get("PHẦN III")
    if p3:
        ppq = p3.get("points_per_q") or 0.5
        for q in (p3.get("questions") or []):
            user    = str(answers.get(f"III_{q.get('question_number')}") or "").strip().lower()
            correct = str(q.get("answer") or "").strip().lower()
            if user and correct and user == correct:
                score += ppq

    for key, prefix, default in (("TIẾNG ANH", "EN", 0.25), ("READING", "RD", 0.25)):
        sec = secs.get(key)
        if sec:
            ppq = sec.get("points_per_q") or default
            for q in (sec.get("questions") or []):
                if q.get("answer") and answers.get(f"{prefix}_{q.get('question_number')}") == q.get("answer"):
                    score += ppq

    return _round2(score)


def _calc_max_score(exam: dict) -> float:
    secs = exam.get("sections") or {}
    m = 0.0
    p1 = secs.get("PHẦN I")
    if p1: m += len(p1.get("questions") or []) * (p1.get("points_per_q") or 0.25)
    p2 = secs.get("PHẦN II")
    if p2: m += len(p2.get("questions") or []) * (p2.get("points_per_q") or 1.0)
    p3 = secs.get("PHẦN III")
    if p3: m += len(p3.get("questions") or []) * (p3.get("points_per_q") or 0.5)
    for key, default in (("TIẾNG ANH", 0.25), ("READING", 0.25)):
        sec = secs.get(key)
        if sec:
            ppq = sec.get("points_per_q") or default
            m += sum(1 for q in (sec.get("questions") or []) if q.get("answer")) * ppq
    # TỰ LUẬN — điểm tối đa = tổng điểm GV đặt cho từng câu (chấm tay)
    essay = secs.get("TỰ LUẬN")
    if essay:
        m += sum(_to_float(q.get("points")) for q in (essay.get("questions") or []))
    return _round2(m)


def _answer_stats(exam: dict, answers: dict) -> dict:
    """Số câu đúng / tổng số câu chấm tự động của một bài nộp — dùng cho cột
    "Đúng/Tổng" ở trang Lịch sử làm bài. Đếm theo CÂU của đề gốc (PHẦN II là 1
    câu, chỉ tính đúng khi đúng cả 4 ý) để khớp với con số "câu đúng" ở trang
    xem lại bài; phần TỰ LUẬN không tính vì giáo viên chấm tay."""
    answers = answers or {}
    secs    = exam.get("sections") or {}
    correct = total = 0

    p1 = secs.get("PHẦN I")
    if p1:
        for q in (p1.get("questions") or []):
            if q.get("answer") is None:
                continue
            total += 1
            if answers.get(f"I_{q.get('question_number')}") == q.get("answer"):
                correct += 1

    p2 = secs.get("PHẦN II")
    if p2:
        for q in (p2.get("questions") or []):
            user = answers.get(f"II_{q.get('question_number')}")
            user = user if isinstance(user, dict) else {}
            subs = [s for s in (q.get("sub_questions") or []) if s.get("correct_answer") is not None]
            if not subs:
                continue
            total += 1
            if all(user.get(s.get("label")) == s.get("correct_answer") for s in subs):
                correct += 1

    p3 = secs.get("PHẦN III")
    if p3:
        for q in (p3.get("questions") or []):
            ans = str(q.get("answer") or "").strip().lower()
            if not ans:
                continue
            total += 1
            if str(answers.get(f"III_{q.get('question_number')}") or "").strip().lower() == ans:
                correct += 1

    for key, prefix in (("TIẾNG ANH", "EN"), ("READING", "RD")):
        sec = secs.get(key)
        if not sec:
            continue
        for q in (sec.get("questions") or []):
            if not q.get("answer"):
                continue
            total += 1
            if answers.get(f"{prefix}_{q.get('question_number')}") == q.get("answer"):
                correct += 1

    return {"correctCount": correct, "questionCount": total}


def _to_float(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _manual_total(manual_scores) -> float:
    """Tổng điểm chấm tay hợp lệ từ dict {TL_n: điểm}."""
    if not isinstance(manual_scores, dict):
        return 0.0
    return sum(_to_float(v) for v in manual_scores.values())


MAX_COMMENT_LEN = 1000   # ~15 dòng cho một câu — đủ cho nhận xét thật, không cho dán cả bài


def _clean_comments(raw, allowed_keys) -> dict:
    """Nhận xét GV nhập cho từng câu tự luận → dict sạch {TL_n: "..."}.
    Bỏ key không khớp câu nào của đề (như đang làm với điểm), bỏ nhận xét rỗng — nhờ
    đó "xoá nhận xét" chỉ cần gửi chuỗi rỗng — và cắt bớt phần vượt giới hạn."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for key, val in raw.items():
        if key not in allowed_keys or not isinstance(val, str):
            continue
        # strip lần 2 sau khi cắt: cắt giữa chừng đừng để treo lại khoảng trắng cuối
        text = val.strip()[:MAX_COMMENT_LEN].strip()
        if text:
            out[key] = text
    return out


def _recompute_submissions(exam_id: str, exam: dict) -> int:
    """Chấm lại toàn bộ bài nộp theo đáp án hiện tại của đề. Trả về số bài đã đổi điểm."""
    max_score = _calc_max_score(exam)
    updated = 0
    for sub in db.get_submissions(exam_id):
        # Điểm tự động chấm lại + giữ nguyên điểm tự luận GV đã chấm tay
        new_score = _round2(_calc_score(exam, sub.get("answers") or {})
                            + _manual_total(sub.get("manualScores")))
        if sub.get("score") != new_score or sub.get("maxScore") != max_score:
            db.update_submission_score(sub["id"], new_score, max_score)
            updated += 1
    return updated


def _can_manage_exam(exam: dict, caller_id) -> bool:
    """Người gọi có quyền tạo/sửa/xóa đề thi này không: giáo viên (chính hoặc
    co-teacher) của lớp sở hữu đề, hoặc — với đề "mồ côi" (chưa gắn lớp, tạo
    trước khi có tính năng scope-theo-lớp) — chính người đã tạo ra đề."""
    if not caller_id:
        return False
    cid = str(caller_id)
    class_id = exam.get("classId")
    if class_id:
        cls = db.get_class(class_id)
        if cls and _is_class_teacher(cls, cid):
            return True
    return str(exam.get("createdBy") or "") == cid


def _strip_answers(exam: dict) -> dict:
    """Bản copy của đề thi đã bỏ đáp án đúng khỏi mọi câu hỏi — dùng khi trả đề
    cho người không phải giáo viên sở hữu (học sinh làm bài thật, khách vãng lai)."""
    stripped = copy.deepcopy(exam)
    for section in (stripped.get("sections") or {}).values():
        for q in (section.get("questions") or []):
            q.pop("answer", None)
            for sub in (q.get("sub_questions") or []):
                sub.pop("correct_answer", None)
    return stripped


@app.post("/api/exams/{exam_id}")
async def upsert_exam(exam_id: str, request: Request, caller: dict = Depends(require_auth)):
    """Lưu hoặc cập nhật một đề thi lên server. Nếu đáp án đổi → chấm lại bài đã nộp."""
    body = await request.json()
    existing = db.get_exam(exam_id) or {}
    caller_id = caller["id"]
    if not existing:
        class_id = body.get("classId")
        if not class_id:
            return JSONResponse({"error": "Thiếu lớp học cho đề thi mới"}, status_code=400)
        cls = db.get_class(class_id)
        if not cls or not _is_class_teacher(cls, caller_id):
            return JSONResponse({"error": "Không có quyền tạo đề cho lớp này"}, status_code=403)
    elif not _can_manage_exam(existing, caller_id):
        return JSONResponse({"error": "Không có quyền sửa đề thi này"}, status_code=403)
    body.setdefault("resultsRevealed", existing.get("resultsRevealed", False))
    # Cài đặt hiển thị (Điểm & Đáp án): payload không kèm thì GIỮ cấu hình đang có
    # (lưu đề sau khi sửa câu hỏi không được reset cài đặt của giáo viên). Đề mới
    # mặc định: hiện điểm ngay sau khi nộp, mở đáp án sau khi đóng đề.
    if "showScoreType" not in body:
        body["showScoreType"] = existing.get("showScoreType") if existing else SHOW_AFTER_SUBMIT
    if "showAnswerType" not in body:
        body["showAnswerType"] = existing.get("showAnswerType") if existing else SHOW_AFTER_CLOSE
    if "answerMinScore" not in body:
        body["answerMinScore"] = existing.get("answerMinScore") if existing else None
    body.pop("submissions", None)
    db.upsert_exam(exam_id, body)

    # Tự động chấm lại điểm khi đề có câu hỏi (tránh zero hóa nếu payload thiếu sections)
    rescored = 0
    if body.get("sections"):
        try:
            rescored = _recompute_submissions(exam_id, body)
        except Exception as exc:
            print(f"[rescore] error for {exam_id}: {exc}")

    return {"ok": True, "id": exam_id, "rescored": rescored}


@app.get("/api/exams/{exam_id}")
async def get_exam(exam_id: str, caller: Optional[dict] = Depends(get_current_user)):
    """Lấy đề thi theo ID (không trả về submissions). Route công khai (học sinh
    làm bài/xem đề qua link không cần đăng nhập). Ẩn đáp án đúng khỏi response
    trừ khi người gọi là giáo viên sở hữu đề (suy từ session token, không còn
    tự khai), hoặc đề đang bật chế độ luyện tập (practiceSettings.enabled — nơi
    đáp án được cố ý hiển thị ngay sau mỗi câu, đã có mật khẩu/lịch riêng ở
    practice-verify)."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    is_owner = _can_manage_exam(exam, caller["id"] if caller else None)
    practice_open = bool((exam.get("practiceSettings") or {}).get("enabled"))
    if not is_owner and not practice_open:
        exam = _strip_answers(exam)
    return exam


@app.delete("/api/exams/{exam_id}")
async def delete_exam_endpoint(exam_id: str, caller: dict = Depends(require_auth)):
    """Giáo viên xóa đề thi. (Trước đây route này không tồn tại nên nút xóa
    chỉ xóa localStorage — đề 'sống lại' khi mở máy khác.)
    Kèm dọn các lần giao bài trong lớp đang trỏ vào đề này."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền xóa đề thi này"}, status_code=403)
    if not db.delete_exam(exam_id):
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    return {"ok": True}


def _asgn_candidates(cls, exam_id):
    """Các lần giao bài trong lớp dùng đề exam_id (một đề có thể giao nhiều lần)."""
    return [a for a in (cls.get("assignments") or []) if a.get("examId") == exam_id]


def _legacy_owner_id(cands):
    """Bài nộp cũ (chưa gắn assignmentId) được tính cho lần giao bài SỚM NHẤT."""
    if not cands:
        return None
    return min(cands, key=lambda a: a.get("createdAt") or "").get("id")


def _sub_belongs_to_asgn(sub, asgn_id, legacy_owner):
    """Bài nộp thuộc lần giao bài asgn_id? Bài cũ không có assignmentId
    được quy về lần giao bài sớm nhất (legacy_owner)."""
    sa = sub.get("assignmentId")
    if sa:
        return str(sa) == str(asgn_id)
    return legacy_owner is not None and str(asgn_id) == str(legacy_owner)


def _is_class_member(cls, student_id, email=None):
    """Học sinh có thuộc lớp không — khớp theo userId hoặc email."""
    if student_id is None:
        return False
    sid = str(student_id)
    em = (email or "").strip().lower()
    if not em:
        try:
            u = db.get_user_by_id(sid)
            em = ((u or {}).get("email") or "").strip().lower()
        except Exception:
            em = ""
    for m in cls.get("members", []):
        if str(m.get("userId")) == sid:
            return True
        if em and (m.get("email") or "").strip().lower() == em:
            return True
    return False


def _exam_assignment(cls_id, exam_id, asgn_id=None):
    """Lấy assignment của một lớp cho đề exam_id.
    Trả về (cls, asgn, legacy_owner_id). asgn_id có giá trị → lấy đúng lần giao
    bài đó; không có → lấy lần giao mới nhất (tương thích link cũ)."""
    cls = db.get_class(cls_id) if cls_id else None
    if not cls:
        return None, None, None
    cands = _asgn_candidates(cls, exam_id)
    if not cands:
        return cls, None, None
    legacy = _legacy_owner_id(cands)
    if asgn_id:
        asgn = next((a for a in cands if str(a.get("id")) == str(asgn_id)), None)
        return cls, asgn, legacy
    cands.sort(key=lambda a: a.get("createdAt") or "", reverse=True)
    return cls, cands[0], legacy


# ─── Cài đặt hiển thị (Điểm & Đáp án) ─────────────────────────────────────────
# Cùng một thang giá trị cho cả điểm lẫn đáp án:
SHOW_NEVER        = 0   # không cho học sinh xem
SHOW_AFTER_SUBMIT = 1   # ngay sau khi nộp bài
SHOW_AFTER_CLOSE  = 2   # sau khi hết hạn / đóng đề
SHOW_MANUAL       = 3   # khi giáo viên chủ động công bố (cờ resultsRevealed)


def _parse_iso(value):
    """ISO string → datetime (aware, UTC). Không parse được → None."""
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None
    return d if d.tzinfo else d.replace(tzinfo=_tz.utc)


def _close_time_for(exam: dict, sub: Optional[dict] = None) -> Optional[str]:
    """Thời điểm "đóng đề" áp dụng cho một bài nộp.
    Bài nộp trong lớp lấy hạn của ĐÚNG lần giao bài đó (một đề giao cho nhiều lớp
    có thể đóng vào các giờ khác nhau); bài nộp qua link lẻ lấy settings.closeTime."""
    if sub and sub.get("classId"):
        _, asgn, _ = _exam_assignment(sub.get("classId"), sub.get("examId") or exam.get("id"),
                                      sub.get("assignmentId"))
        if asgn:
            return asgn.get("closeTime") or asgn.get("dueDate")
    # examCloseTime: bản rút gọn kèm sẵn trong danh sách bài nộp của học sinh
    # (get_submissions_by_student không nạp cả đề để lấy settings).
    return (exam.get("settings") or {}).get("closeTime") or exam.get("examCloseTime")


def _gate(kind: int, exam: dict, close_iso, now) -> tuple[bool, Optional[str]]:
    """(đã mở chưa, mở lúc nào). unlockAt chỉ có với mốc "sau khi đóng đề" —
    các mốc còn lại không hẹn trước được giờ mở."""
    if kind == SHOW_AFTER_SUBMIT:
        return True, None
    if kind == SHOW_AFTER_CLOSE:
        close = _parse_iso(close_iso)
        if not close:
            return False, None          # chưa đặt hạn đóng → coi như chưa tới lúc mở
        return now >= close, close_iso
    if kind == SHOW_MANUAL:
        return bool(exam.get("resultsRevealed")), None
    return False, None                   # SHOW_NEVER


def _display_state(exam: dict, sub: Optional[dict] = None) -> dict:
    """Học sinh được xem gì với bài nộp này, và nếu chưa thì bao giờ mở.
    Quy ước: ĐÁP ÁN chỉ mở khi ĐIỂM đã mở — tránh cảnh thấy lời giải mà không
    biết mình được mấy điểm (và để mọi màn hình xem lại bài luôn có đủ dữ liệu)."""
    # Thiếu cấu hình (dữ liệu cũ, dict dựng tay) thì hiểu là "hiện ngay sau khi nộp"
    # — không được rơi về 0 (= khoá sạch), vì đó là hành vi sai lệch nhất.
    def _kind(v):
        return SHOW_AFTER_SUBMIT if v is None else int(v)

    score_type  = _kind(exam.get("showScoreType"))
    answer_type = _kind(exam.get("showAnswerType"))
    min_score   = exam.get("answerMinScore")
    now   = datetime.now(_tz.utc)
    close = _close_time_for(exam, sub)

    score_ok,  score_at  = _gate(score_type,  exam, close, now)
    answer_ok, answer_at = _gate(answer_type, exam, close, now)
    answer_ok = answer_ok and score_ok

    # Ngưỡng điểm: chỉ mở đáp án cho bài đạt từ X/10 trở lên (khuyến khích học lại).
    below_min = False
    if answer_ok and min_score is not None and sub is not None:
        scaled = _scaled_score(sub.get("score"), sub.get("maxScore"))
        below_min = scaled is None or scaled < float(min_score)
        if below_min:
            answer_ok = False

    return {
        "showScoreType":  score_type,
        "showAnswerType": answer_type,
        "answerMinScore": min_score,
        "scoreVisible":   score_ok,
        "answerVisible":  answer_ok,
        "scoreUnlockAt":  None if score_ok  else score_at,
        "answerUnlockAt": None if answer_ok else answer_at,
        "answerBelowMin": below_min,
        "closeTime":      close,
    }


def _scaled_score(score, max_score):
    """Quy điểm về thang 10 (khớp scaledScore ở frontend). None nếu chưa có điểm."""
    if score is None:
        return None
    if not max_score or max_score <= 0:
        return _round2(score)
    return _round2(score / max_score * 10)


# ─── Vé bắt đầu làm bài (xác nhận học sinh bấm "Bắt đầu", không chỉ có URL) ───
ATTEMPT_TICKETS: dict[str, dict] = {}
ATTEMPT_TICKET_TTL = 8 * 3600     # đủ dài cho một lượt thi bất kỳ


def _purge_attempt_tickets():
    now = datetime.now(_tz.utc).timestamp()
    for key in [k for k, v in ATTEMPT_TICKETS.items() if v.get("exp", 0) < now]:
        ATTEMPT_TICKETS.pop(key, None)


def _count_attempts(exam_id: str, student_id, cls_id, asgn_id, legacy_owner) -> int:
    """Số lượt học sinh đã nộp cho ĐÚNG lần giao bài này."""
    try:
        return sum(
            1 for s in db.get_submissions(exam_id)
            if str(s.get("studentId")) == str(student_id)
            and str(s.get("classId")) == str(cls_id)
            and _sub_belongs_to_asgn(s, asgn_id, legacy_owner)
        )
    except Exception:
        return 0


@app.post("/api/exams/{exam_id}/attempt-start")
async def start_exam_attempt(exam_id: str, request: Request, caller: dict = Depends(require_auth)):
    """Xác nhận học sinh THỰC SỰ bấm "Bắt đầu làm bài" cho một lượt cụ thể.

    Màn hình làm bài chỉ mở khi có vé do route này cấp, nên chỉ dán lại URL
    #take/... hay bấm Back về history cũ sẽ không nhảy thẳng vào đề — luôn phải
    qua một lần server kiểm tra: còn là thành viên lớp, đề đang trong giờ, và
    còn lượt làm. Vé chỉ dùng được một lần (tiêu khi nộp bài)."""
    body    = await request.json()
    cls_id  = body.get("classId") or None
    asgn_id = body.get("assignmentId") or None

    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)

    student_id = caller["id"]
    now = datetime.now(_tz.utc)

    def _parse(iso):
        try:
            return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        except Exception:
            return None

    used = None
    max_attempts = None

    if cls_id:
        cls, asgn, legacy_owner = _exam_assignment(cls_id, exam_id, asgn_id)
        if not cls:
            return JSONResponse({"error": "Lớp học không còn tồn tại."}, status_code=403)
        # Giáo viên của lớp vẫn mở được để xem thử đề bằng link; học sinh phải còn là thành viên.
        if not _is_class_member(cls, student_id, caller.get("email")) and not _is_class_teacher(cls, student_id):
            return JSONResponse({"error": "Bạn không (còn) thuộc lớp này nên không vào làm bài được."}, status_code=403)
        if asgn_id and not asgn:
            return JSONResponse({"error": "Bài tập này đã bị gỡ khỏi lớp."}, status_code=403)
        if asgn:
            asgn_id = asgn.get("id")
            open_t = _parse(asgn.get("openTime"))
            close  = _parse(asgn.get("closeTime") or asgn.get("dueDate"))
            if open_t and now < open_t:
                return JSONResponse({"error": "Đề thi chưa mở."}, status_code=403)
            if close and now > close:
                return JSONResponse({"error": "Đã quá thời hạn làm bài."}, status_code=403)
            max_attempts = asgn.get("maxAttempts")
            used = _count_attempts(exam_id, student_id, cls_id, asgn_id, legacy_owner)
            if max_attempts and used >= int(max_attempts):
                return JSONResponse({"error": f"Bạn đã làm đủ {max_attempts} lần cho phép."}, status_code=403)
    else:
        # Đề mở bằng link công khai: phải đã phát hành và đang trong giờ
        settings = exam.get("settings") or {}
        if not exam.get("published"):
            return JSONResponse({"error": "Đề thi chưa được phát hành."}, status_code=403)
        open_t = _parse(settings.get("openTime"))
        close  = _parse(settings.get("closeTime"))
        if open_t and now < open_t:
            return JSONResponse({"error": "Đề thi chưa mở."}, status_code=403)
        if close and now > close:
            return JSONResponse({"error": "Đề thi đã đóng."}, status_code=403)

    _purge_attempt_tickets()
    ticket = secrets.token_urlsafe(24)
    ATTEMPT_TICKETS[ticket] = {
        "examId": exam_id, "studentId": str(student_id),
        "classId": str(cls_id) if cls_id else None,
        "assignmentId": str(asgn_id) if asgn_id else None,
        "startedAt": now.isoformat(),
        "exp": now.timestamp() + ATTEMPT_TICKET_TTL,
    }
    return {
        "ok": True, "ticket": ticket, "startedAt": now.isoformat(),
        "attemptsUsed": used, "maxAttempts": max_attempts,
    }


@app.post("/api/exams/{exam_id}/submit")
async def submit_exam(exam_id: str, request: Request, caller: Optional[dict] = Depends(get_current_user)):
    """Học sinh nộp bài thi. Route công khai (luyện tập/đề public không cần đăng
    nhập) — nhưng khi nộp QUA LỚP và có đăng nhập, danh tính lấy từ session token
    (không tin studentId client tự khai) để tránh học sinh mạo danh bạn cùng lớp."""
    body = await request.json()
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)

    # Nếu nộp qua LỚP: học sinh phải là thành viên; kiểm tra cửa sổ thời gian
    # & số lần làm tối đa THEO TỪNG LẦN GIAO BÀI (một đề có thể giao nhiều lần).
    cls_id       = body.get("classId")
    asgn_id      = body.get("assignmentId") or None
    max_attempts = None
    legacy_owner = None
    student_id   = caller["id"] if (caller and cls_id) else body.get("studentId")
    if cls_id:
        cls, asgn, legacy_owner = _exam_assignment(cls_id, exam_id, asgn_id)
        if not cls:
            return JSONResponse({"error": "Lớp học không còn tồn tại."}, status_code=403)
        if not _is_class_member(cls, student_id):
            return JSONResponse(
                {"error": "Bạn không (còn) thuộc lớp này nên không thể nộp bài qua lớp."},
                status_code=403)
        if asgn_id and not asgn:
            return JSONResponse({"error": "Bài tập này đã bị gỡ khỏi lớp."}, status_code=403)
        if asgn:
            asgn_id = asgn.get("id")   # link cũ không kèm assignmentId → gắn theo lần giao phù hợp
            now = datetime.now(_tz.utc)
            close = asgn.get("closeTime") or asgn.get("dueDate")
            try:
                if close and now > datetime.fromisoformat(str(close).replace("Z", "+00:00")):
                    return JSONResponse({"error": "Đã quá thời hạn làm bài."}, status_code=403)
            except Exception:
                pass
            max_attempts = asgn.get("maxAttempts")

    # Điểm do SERVER chấm từ answers — không tin điểm client gửi lên
    # (client có thể POST thẳng score giả). Đề không có sections (hiếm) mới
    # đành dùng điểm client như trước.
    answers = body.get("answers") or {}
    if exam.get("sections"):
        score     = _calc_score(exam, answers)
        max_score = _calc_max_score(exam)
    else:
        score     = body.get("score")
        max_score = body.get("maxScore")

    submission = {
        "submittedAt": body.get("submittedAt"),
        "startedAt":   body.get("startedAt"),
        "timeSpent":   body.get("timeSpent"),   # giây làm bài
        "violationCount": body.get("violationCount"),   # số lần vi phạm khóa màn hình
        "studentName":  body.get("studentName", "Ẩn danh"),
        "studentId":    student_id,
        "answers":      answers,
        "score":        score,
        "maxScore":     max_score,
        "className":    body.get("className"),
        "classId":      body.get("classId"),
        "assignmentId": asgn_id if cls_id else None,
        "manualScores": {},   # GV chấm câu tự luận sau khi nộp
        # Bản đồ trộn câu/đáp án học sinh thấy lúc làm bài (nếu đề bật shuffleQuestions) —
        # lưu lại để "xem lại bài làm" hiển thị đúng thứ tự/nhãn câu học sinh đã thấy,
        # thay vì tụt về thứ tự/số câu gốc (gây lệch với lúc làm bài thật).
        "shuffleMap":   body.get("shuffleMap") or None,
    }
    # Tiêu vé bắt đầu làm bài (nếu client gửi kèm) — mỗi lần bấm "Bắt đầu làm bài"
    # chỉ nộp được một bài; bài cũ/luyện tập không gửi vé thì vẫn nộp bình thường.
    ticket = body.get("ticket")
    if ticket:
        info = ATTEMPT_TICKETS.get(ticket)
        if info and str(info.get("studentId")) == str(student_id) and info.get("examId") == exam_id:
            ATTEMPT_TICKETS.pop(ticket, None)

    # Đếm số lần đã làm + insert trong CÙNG transaction (khóa advisory) — hai
    # request nộp song song không thể cùng lách qua giới hạn maxAttempts.
    ok, result = db.add_submission_guarded(exam_id, submission, max_attempts, legacy_owner)
    if not ok:
        return JSONResponse(
            {"error": f"Bạn đã làm đủ {max_attempts} lần cho phép."}, status_code=403)
    # Trả kèm điểm SERVER đã chấm để client hiển thị ngay — client không còn nhận
    # được đáp án đúng qua GET /api/exams/{id} nên không thể tự tính điểm nữa.
    # Đề đặt "chỉ xem điểm sau khi đóng đề / khi GV công bố" thì KHÔNG trả điểm về
    # ở đây, chỉ trả mốc sẽ mở để màn hình nộp bài báo lại cho học sinh.
    vis = _display_state(exam, {**submission, "examId": exam_id})
    return {
        "ok": True, "submissionIndex": result,
        "score":    score     if vis["scoreVisible"] else None,
        "maxScore": max_score if vis["scoreVisible"] else None,
        "scoreVisible":   vis["scoreVisible"],
        "scoreUnlockAt":  vis["scoreUnlockAt"],
        "showScoreType":  vis["showScoreType"],
        "answerVisible":  vis["answerVisible"],
        "answerUnlockAt": vis["answerUnlockAt"],
        "showAnswerType": vis["showAnswerType"],
    }


@app.get("/api/exams/{exam_id}/submissions")
async def get_submissions(exam_id: str, caller: dict = Depends(require_auth)):
    """Giáo viên xem danh sách bài nộp."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền xem bài nộp của đề này"}, status_code=403)
    subs = db.get_submissions(exam_id)
    return {
        "submissions":     subs,
        "resultsRevealed": exam.get("resultsRevealed", False),
        "hideResults":     (exam.get("settings") or {}).get("hideResults", False),
        "classes":         exam.get("classes", []),
        "showScoreType":   exam.get("showScoreType"),
        "showAnswerType":  exam.get("showAnswerType"),
        "answerMinScore":  exam.get("answerMinScore"),
    }


@app.get("/api/students/{student_id}/submissions")
async def get_student_submissions(student_id: str, caller: dict = Depends(require_auth)):
    """Học sinh xem lịch sử làm bài của chính mình (mọi đề đã nộp). Điểm/đáp án của
    từng lần làm bị che theo "Cài đặt hiển thị" của đề (chưa tới mốc mở, GV chưa
    công bố, hoặc chưa đạt ngưỡng điểm) — kèm mốc sẽ mở để màn hình báo lại."""
    if str(caller["id"]) != str(student_id):
        return JSONResponse({"error": "Không có quyền xem lịch sử làm bài của người khác"}, status_code=403)
    subs = db.get_submissions_by_student(student_id)
    exam_cache: dict[str, dict] = {}   # 1 lần đọc/đề, nhiều lần làm dùng chung
    for s in subs:
        # get_submissions_by_student đã kèm sẵn cấu hình hiển thị của đề
        vis = _display_state(s, s)
        s.update({k: vis[k] for k in ("scoreVisible", "answerVisible", "scoreUnlockAt",
                                      "answerUnlockAt", "answerBelowMin")})
        # Đây là endpoint DANH SÁCH: chỉ cần biết "có nhận xét hay không" để mở nút
        # Xem lại + gắn dấu, nội dung đọc ở endpoint review. pop() phải đứng TRƯỚC
        # nhánh che bên dưới, không thì bài chưa mở điểm vẫn lọt nhận xét ra ngoài
        # (nhận xét thường tiết lộ luôn đáp án).
        notes = s.pop("manualComments", None) or {}
        s["hasComments"] = bool(notes) and vis["scoreVisible"]
        if not vis["scoreVisible"]:
            s["score"] = None
            s["maxScore"] = None
            s["answers"] = {}
            continue
        # Số câu đúng/tổng câu cho bảng lịch sử (chỉ phần chấm tự động)
        eid = str(s.get("examId"))
        if eid not in exam_cache:
            exam_cache[eid] = db.get_exam(eid) or {}
        s.update(_answer_stats(exam_cache[eid], s.get("answers")))
    return {"submissions": subs}


@app.get("/api/exams/{exam_id}/submissions/{sub_id}/review")
async def review_submission(exam_id: str, sub_id: int, caller: dict = Depends(require_auth)):
    """Xem lại chi tiết một bài đã làm: đề thi (kèm đáp án đúng), đáp án học sinh
    đã chọn và điểm — cho chính học sinh đã nộp bài đó, hoặc giáo viên sở hữu đề.
    Học sinh chỉ nhận đủ dữ liệu khi "Cài đặt hiển thị" của đề đã mở đáp án; chưa
    tới lúc thì trả về cờ revealed=False kèm mốc sẽ mở (và điểm, nếu điểm đã mở)."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    sub = next((s for s in db.get_submissions(exam_id) if str(s["id"]) == str(sub_id)), None)
    if not sub:
        return JSONResponse({"error": "Không tìm thấy bài nộp"}, status_code=404)

    is_manager = _can_manage_exam(exam, caller["id"])
    is_owner   = str(sub.get("studentId") or "") == str(caller["id"])
    if not is_manager and not is_owner:
        return JSONResponse({"error": "Không có quyền xem bài nộp này"}, status_code=403)

    vis = _display_state(exam, {**sub, "examId": exam_id})
    if is_manager:
        # Giáo viên luôn xem được — cấu hình hiển thị chỉ áp cho học sinh.
        return {"revealed": True, "exam": exam, "submission": sub,
                **vis, "scoreVisible": True, "answerVisible": True}
    if not vis["answerVisible"]:
        # Nhận xét KHÔNG phải đáp án: em điểm thấp mới là em cần đọc nhất, nên mở ngay
        # khi ĐIỂM đã mở — không chờ mốc mở đáp án, không xét answerMinScore.
        notes = []
        if vis["scoreVisible"]:
            cmts   = sub.get("manualComments") or {}
            manual = sub.get("manualScores") or {}
            essay  = (exam.get("sections") or {}).get("TỰ LUẬN") or {}
            # Duyệt theo thứ tự câu TRONG ĐỀ (không phải thứ tự key của dict), và trả
            # kèm số câu/điểm: màn hình khoá không nhận object exam nên tự nó không
            # biết "TL_1" là câu mấy, được mấy điểm.
            for q in (essay.get("questions") or []):
                key = f"TL_{q.get('question_number')}"
                if not cmts.get(key):
                    continue
                notes.append({
                    "key":            key,
                    "questionNumber": q.get("question_number"),
                    "comment":        cmts[key],
                    "score":          manual.get(key),
                    "max":            _to_float(q.get("points")),
                })
        return {
            "revealed": False,
            "submission": {
                "score":    sub.get("score")    if vis["scoreVisible"] else None,
                "maxScore": sub.get("maxScore") if vis["scoreVisible"] else None,
            },
            "essayNotes": notes,
            **vis,
        }

    return {"revealed": True, "exam": exam, "submission": sub, **vis}


@app.post("/api/exams/{exam_id}/submissions/{sub_id}/grade")
async def grade_essay_submission(exam_id: str, sub_id: str, request: Request, caller: dict = Depends(require_auth)):
    """Giáo viên chấm tay câu tự luận (TỰ LUẬN) cho một bài nộp.
    body: { manualScores: { "TL_1": 1.5, ... }, manualComments: { "TL_1": "..." } }.
    Điểm mỗi câu bị kẹp trong [0, điểm tối đa của câu]; điểm tổng = điểm tự động
    (trắc nghiệm/trả lời ngắn) + tổng điểm tự luận. Nhận xét độc lập với điểm: ghi
    nhận xét mà chưa cho điểm vẫn lưu được, và ngược lại."""
    body = await request.json()
    manual_in = body.get("manualScores") or {}
    # KHÔNG "or {}": phải phân biệt "client không gửi field" (giữ nguyên nhận xét cũ)
    # với "gửi map rỗng" (GV đã xoá hết nhận xét).
    comments_in = body.get("manualComments")
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền chấm đề thi này"}, status_code=403)

    # Điểm tối đa hợp lệ theo từng câu tự luận
    essay = (exam.get("sections") or {}).get("TỰ LUẬN") or {}
    max_by_key = {f"TL_{q.get('question_number')}": _to_float(q.get("points"))
                  for q in (essay.get("questions") or [])}

    clean: dict = {}
    for key, val in (manual_in.items() if isinstance(manual_in, dict) else []):
        if key not in max_by_key:
            continue
        v = max(0.0, min(_to_float(val), max_by_key[key]))
        clean[key] = _round2(v)

    # None = client không gửi → giữ nguyên nhận xét đã lưu trong DB
    clean_notes = None if comments_in is None else _clean_comments(comments_in, set(max_by_key))

    sub = next((s for s in db.get_submissions(exam_id) if str(s.get("id")) == str(sub_id)), None)
    if not sub:
        return JSONResponse({"error": "Không tìm thấy bài nộp"}, status_code=404)

    auto  = _calc_score(exam, sub.get("answers") or {})
    total = _round2(auto + _manual_total(clean))
    # Ghi lại cả maxScore theo đề hiện tại: đề có thể đã đổi thang điểm sau khi học
    # sinh nộp, giữ mẫu số cũ thì điểm quy về thang 10 mỗi màn hình một khác.
    max_score = _calc_max_score(exam)
    if not db.update_submission_grade(sub_id, clean, total, max_score, clean_notes):
        return JSONResponse({"error": "Không cập nhật được điểm"}, status_code=500)
    return {"ok": True, "score": total, "maxScore": max_score, "manualScores": clean,
            "manualComments": clean_notes if clean_notes is not None
                              else (sub.get("manualComments") or {})}


@app.delete("/api/exams/{exam_id}/submissions/{sub_id}")
async def delete_one_submission(exam_id: str, sub_id: str, caller: dict = Depends(require_auth)):
    """Giáo viên xóa MỘT bài nộp (một lần làm) theo id — dùng cho link công khai."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền xóa bài nộp của đề này"}, status_code=403)
    if not db.delete_submission(sub_id):
        return JSONResponse({"error": "Không tìm thấy bài nộp"}, status_code=404)
    return {"ok": True}


@app.post("/api/exams/{exam_id}/submissions/delete-student")
async def delete_student_submissions(exam_id: str, request: Request, caller: dict = Depends(require_auth)):
    """Giáo viên xóa TẤT CẢ bài làm của một học sinh cho đề này.
    Truyền classId để giới hạn trong một lớp; bỏ trống = bài nộp qua link công khai."""
    body = await request.json()
    student_id = body.get("studentId")
    class_id   = body.get("classId") or None
    asgn_id    = body.get("assignmentId") or None
    if student_id is None:
        return JSONResponse({"error": "Thiếu studentId"}, status_code=400)
    if class_id:
        cls = db.get_class(class_id)
        if not cls or not _is_class_teacher(cls, caller["id"]):
            return JSONResponse({"error": "Không có quyền xóa bài nộp trong lớp này"}, status_code=403)
    else:
        exam = db.get_exam(exam_id)
        if not exam or not _can_manage_exam(exam, caller["id"]):
            return JSONResponse({"error": "Không có quyền xóa bài nộp của đề này"}, status_code=403)
    # Bài nộp cũ (chưa gắn assignment_id) chỉ bị xóa kèm khi xóa từ lần giao bài
    # sớm nhất — khớp với cách chúng được hiển thị.
    include_legacy = True
    if class_id and asgn_id:
        cls = db.get_class(class_id)
        if cls:
            cands = _asgn_candidates(cls, exam_id)
            include_legacy = not cands or str(_legacy_owner_id(cands)) == str(asgn_id)
    n = db.delete_submissions_for_student(exam_id, student_id, class_id, asgn_id, include_legacy)
    return {"ok": True, "deleted": n}


@app.get("/api/exams/{exam_id}/display-settings")
async def get_display_settings(exam_id: str, caller: dict = Depends(require_auth)):
    """Cấu hình hiển thị điểm/đáp án hiện tại của đề (cho modal cài đặt của GV)."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền xem cài đặt đề này"}, status_code=403)
    return {
        "showScoreType":   exam.get("showScoreType", SHOW_AFTER_SUBMIT),
        "showAnswerType":  exam.get("showAnswerType", SHOW_AFTER_SUBMIT),
        "answerMinScore":  exam.get("answerMinScore"),
        "resultsRevealed": bool(exam.get("resultsRevealed")),
        "closeTime":       (exam.get("settings") or {}).get("closeTime"),
        "title":           exam.get("title", ""),
    }


@app.post("/api/exams/{exam_id}/display-settings")
async def save_display_settings(exam_id: str, request: Request, caller: dict = Depends(require_auth)):
    """Giáo viên lưu "Cài đặt hiển thị (Điểm & Đáp án)".
    body: { showScoreType, showAnswerType, answerMinScore, resultsRevealed? }"""
    body = await request.json()
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền sửa cài đặt đề này"}, status_code=403)

    def _kind(v, default):
        try:
            n = int(v)
        except (TypeError, ValueError):
            return default
        return n if n in (SHOW_NEVER, SHOW_AFTER_SUBMIT, SHOW_AFTER_CLOSE, SHOW_MANUAL) else default

    score_type  = _kind(body.get("showScoreType"),  SHOW_AFTER_SUBMIT)
    answer_type = _kind(body.get("showAnswerType"), SHOW_AFTER_CLOSE)
    min_score = body.get("answerMinScore")
    if min_score in ("", None, False):
        min_score = None
    else:
        min_score = max(0.0, min(10.0, _to_float(min_score)))

    if not db.update_exam_display(exam_id, score_type, answer_type, min_score):
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    # Gạt luôn công tắc "đã công bố" khi GV bấm ngay trong modal (mốc thủ công).
    if "resultsRevealed" in body:
        db.update_exam_field(exam_id, "resultsRevealed", bool(body["resultsRevealed"]))
    return {
        "ok": True, "showScoreType": score_type, "showAnswerType": answer_type,
        "answerMinScore": min_score,
        "resultsRevealed": bool(body.get("resultsRevealed", exam.get("resultsRevealed"))),
    }


def _exam_student_ids(exam_id: str) -> list:
    """Học sinh đã nộp đề này — người cần biết ngay khi điểm được công bố/ẩn đi."""
    try:
        return [str(s.get("studentId")) for s in db.get_submissions(exam_id) if s.get("studentId")]
    except Exception:
        return []


@app.post("/api/exams/{exam_id}/reveal")
async def reveal_results(exam_id: str, caller: dict = Depends(require_auth)):
    """Giáo viên công bố kết quả."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền công bố kết quả đề này"}, status_code=403)
    if not db.update_exam_field(exam_id, "resultsRevealed", True):
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    publish(_exam_student_ids(exam_id), {"type": "exam.results", "examId": exam_id})
    return {"ok": True}


@app.post("/api/exams/{exam_id}/hide-results")
async def hide_results_endpoint(exam_id: str, caller: dict = Depends(require_auth)):
    """Giáo viên ẩn kết quả lại."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền ẩn kết quả đề này"}, status_code=403)
    if not db.update_exam_field(exam_id, "resultsRevealed", False):
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    publish(_exam_student_ids(exam_id), {"type": "exam.results", "examId": exam_id})
    return {"ok": True}


@app.post("/api/exams/{exam_id}/toggle-public")
async def toggle_public(exam_id: str, request: Request, caller: dict = Depends(require_auth)):
    """Giáo viên bật/tắt chế độ công khai đề thi."""
    body = await request.json()
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền đổi chế độ công khai đề này"}, status_code=403)
    val = bool(body.get("isPublic", False))
    if not db.update_exam_field(exam_id, "isPublic", val):
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    return {"ok": True, "isPublic": val}


def _questions_preview(exam, max_q: int = 3):
    """Return first max_q question texts across all sections for preview."""
    sections = exam.get("sections") or {}
    preview = []
    for sec_data in sections.values():
        for q in (sec_data.get("questions") or []):
            text = q.get("question_text") or ""
            # Truncate cleanly: try not to cut inside a $...$ LaTeX expression
            if len(text) > 180:
                trunc = text[:180]
                # If odd number of $ → cut before the last unclosed one
                if trunc.count("$") % 2 == 1:
                    trunc = trunc[:trunc.rfind("$")]
                text = trunc.rstrip() + "…"
            preview.append({
                "num":  q.get("question_number", len(preview) + 1),
                "text": text,
            })
            if len(preview) >= max_q:
                return preview
    return preview


@app.get("/api/public-exams")
async def get_public_exams():
    """Danh sách đề thi công khai (không trả về submissions/mật khẩu)."""
    all_exams = db.load_exams()
    result = []
    for exam_id, exam in all_exams.items():
        if not exam.get("isPublic") or not exam.get("published"):
            continue
        s = exam.get("settings") or {}
        ps = exam.get("practiceSettings") or {}
        result.append({
            "id":              exam_id,
            "title":           exam.get("title", ""),
            "totalQuestions":  exam.get("totalQuestions", 0),
            "source":          exam.get("source", ""),
            "createdAt":       exam.get("createdAt"),
            "submissionCount": len(exam.get("submissions", [])),
            "questionsPreview": _questions_preview(exam),
            "settings": {
                "duration":    s.get("duration"),
                "openTime":    s.get("openTime"),
                "closeTime":   s.get("closeTime"),
                "hideResults": s.get("hideResults", False),
            },
            "showScoreType":  exam.get("showScoreType"),
            "showAnswerType": exam.get("showAnswerType"),
            "practiceEnabled": ps.get("enabled", False),
        })
    result.sort(key=lambda e: (e.get("submissionCount", 0), e.get("createdAt") or ""), reverse=True)
    return result


@app.post("/api/exams/{exam_id}/practice-settings")
async def save_practice_settings(exam_id: str, request: Request, caller: dict = Depends(require_auth)):
    """Giáo viên lưu cài đặt chế độ luyện tập."""
    body = await request.json()
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    if not _can_manage_exam(exam, caller["id"]):
        return JSONResponse({"error": "Không có quyền sửa cài đặt luyện tập đề này"}, status_code=403)
    ps = {
        "enabled":   bool(body.get("enabled", False)),
        "password":  body.get("password") or None,
        "openTime":  body.get("openTime") or None,
        "closeTime": body.get("closeTime") or None,
    }
    if not db.update_exam_field(exam_id, "practiceSettings", ps):
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    return {"ok": True}


@app.get("/api/exams/{exam_id}/practice-info")
async def get_practice_info(exam_id: str):
    """Thông tin chế độ luyện tập (public — không trả về mật khẩu)."""
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    ps = exam.get("practiceSettings") or {}
    return {
        "examId":         exam_id,
        "title":          exam.get("title", ""),
        "totalQuestions": exam.get("totalQuestions", 0),
        "enabled":        ps.get("enabled", False),
        "hasPassword":    bool(ps.get("password")),
        "openTime":       ps.get("openTime"),
        "closeTime":      ps.get("closeTime"),
    }


# Mật khẩu giáo viên/giám thị dùng để thoát chế độ khóa màn hình (Shift + 1 + 3).
LOCK_ESCAPE_PASSWORD = "toan_anh_sang"


@app.post("/api/lock/verify")
async def verify_lock_escape(request: Request):
    """Xác minh mật khẩu thoát khóa màn hình (kiểm tra phía server)."""
    body = await request.json()
    pwd  = body.get("password") or ""
    if pwd == LOCK_ESCAPE_PASSWORD:
        return {"ok": True}
    return JSONResponse({"error": "Sai mật khẩu thoát."}, status_code=401)


@app.post("/api/exams/{exam_id}/practice-verify")
async def verify_practice_password(exam_id: str, request: Request):
    """Học sinh xác minh mật khẩu luyện tập."""
    body = await request.json()
    exam = db.get_exam(exam_id)
    if not exam:
        return JSONResponse({"error": "Không tìm thấy"}, status_code=404)
    ps = exam.get("practiceSettings") or {}
    if not ps.get("password"):
        return {"ok": True}
    if body.get("password") != ps["password"]:
        return JSONResponse({"error": "Sai mật khẩu"}, status_code=401)
    return {"ok": True}


# ─── Super Admin endpoints ────────────────────────────────────────────────────

@app.get("/api/admin/stats")
async def admin_stats(caller: dict = Depends(require_admin)):
    """Thống kê tổng quan cho super admin."""
    import psutil
    data = db.load_exams()
    total_exams      = len(data)
    published_exams  = sum(1 for e in data.values() if e.get("published"))
    public_exams     = sum(1 for e in data.values() if e.get("isPublic") and e.get("published"))
    featured_exams   = sum(1 for e in data.values() if e.get("featured"))
    total_subs       = sum(len(e.get("submissions", [])) for e in data.values())
    total_questions  = sum(e.get("totalQuestions", 0) for e in data.values())
    # submissions per day (last 7 days)
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    trend = {}
    for i in range(6, -1, -1):
        d = (now - timedelta(days=i)).strftime("%Y-%m-%d")
        trend[d] = 0
    for exam in data.values():
        for sub in exam.get("submissions", []):
            ts = sub.get("submittedAt", "")
            if ts:
                try:
                    day = ts[:10]
                    if day in trend:
                        trend[day] += 1
                except Exception:
                    pass
    trend_list = [{"date": d, "submissions": v} for d, v in trend.items()]
    # system metrics
    cpu  = psutil.cpu_percent(interval=0.2)
    ram  = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    return {
        "total_exams":     total_exams,
        "published_exams": published_exams,
        "public_exams":    public_exams,
        "featured_exams":  featured_exams,
        "total_submissions": total_subs,
        "total_questions": total_questions,
        "trend": trend_list,
        "system": {
            "cpu_percent":   round(cpu, 1),
            "ram_percent":   round(ram.percent, 1),
            "ram_used_gb":   round(ram.used / 1e9, 1),
            "ram_total_gb":  round(ram.total / 1e9, 1),
            "disk_percent":  round(disk.percent, 1),
            "disk_used_gb":  round(disk.used / 1e9, 1),
            "disk_total_gb": round(disk.total / 1e9, 1),
            "disk_free_gb":  round(disk.free / 1e9, 1),
        },
    }


@app.get("/api/admin/exams")
async def admin_all_exams(caller: dict = Depends(require_admin)):
    """Danh sách tất cả đề thi (kèm submission count) cho super admin."""
    return db.load_exams_meta()


@app.get("/api/my-exams")
async def my_exams(caller: dict = Depends(require_auth)):
    """Đề thi do giáo viên đang đăng nhập tạo (metadata, không kèm sections).
    Nguồn chuẩn cho trang 'Đề thi của tôi' và modal giao đề."""
    return db.load_exams_by_creator(str(caller["id"]))


@app.delete("/api/admin/exams/{exam_id}")
async def admin_delete_exam(exam_id: str, caller: dict = Depends(require_admin)):
    """Super admin xoá đề thi."""
    if not db.delete_exam(exam_id):
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    return {"ok": True}


@app.post("/api/admin/exams/{exam_id}/feature")
async def admin_feature_exam(exam_id: str, request: Request, caller: dict = Depends(require_admin)):
    """Super admin đánh dấu/bỏ đánh dấu đề thi nổi bật."""
    body = await request.json()
    val = bool(body.get("featured", False))
    if not db.update_exam_field(exam_id, "featured", val):
        return JSONResponse({"error": "Không tìm thấy đề thi"}, status_code=404)
    return {"ok": True, "featured": val}


@app.get("/api/admin/config")
async def admin_get_config(caller: dict = Depends(require_admin)):
    """Lấy cấu hình hệ thống."""
    return db.load_config()


@app.post("/api/admin/config")
async def admin_save_config(request: Request, caller: dict = Depends(require_admin)):
    """Lưu cấu hình hệ thống."""
    body = await request.json()
    cfg = db.load_config()
    cfg.update(body)
    db.save_config(cfg)
    return {"ok": True, "config": cfg}


# ─── Nội dung trang chủ (super admin tùy chỉnh được) ─────────────────────────

_SITE_CONTENT_DEFAULT = {
    "info": {
        "name": "Trung tâm Ánh Sáng",
        "phone": "098 532 22 77",
        "phone2": "",
        "fb": "https://www.facebook.com/toan.ly.hoa.thay.duc.di.an",
        "address": "399/1 Trần Hưng Đạo, Đông Hòa, Dĩ An, Bình Dương",
        "heroTitle": "Học chắc kiến thức, sáng con đường thi cử",
        "heroDesc": "Trung tâm Ánh Sáng tại Dĩ An đồng hành cùng học sinh từ lớp 6 đến lớp 12: lớp nhỏ, thầy cô theo sát từng em, học phí phù hợp với phụ huynh.",
        "heroImage": "/img/lop_hoc2.jpg",
        "heroBadge": "1.500+",
        "heroBadgeLabel": "học viên đã theo học",
    },
    "stats": [
        {"value": "12+", "label": "năm kinh nghiệm giảng dạy"},
        {"value": "95%", "label": "học viên tăng từ 2 điểm trở lên"},
        {"value": "8.2", "label": "điểm trung bình thi vào 10 môn Toán"},
        {"value": "6.5+", "label": "IELTS đầu ra trung bình"},
    ],
    "teachers": [
        {"name": "Thầy Đức", "subject": "Toán – Lý – Hóa", "photo": "",
         "bio": "Hơn 12 năm luyện thi vào 10 và tốt nghiệp THPT, nổi tiếng dạy dễ hiểu với học sinh mất gốc."},
        {"name": "Cô Hương", "subject": "Ngữ Văn", "photo": "",
         "bio": "Chuyên luyện nghị luận xã hội và văn học, chấm chữa bài từng em mỗi tuần."},
        {"name": "Cô My", "subject": "Tiếng Anh – IELTS", "photo": "",
         "bio": "IELTS 8.0, phụ trách lớp tiếng Anh phổ thông và luyện IELTS mục tiêu 6.5+."},
    ],
    "courses": [
        {"name": "Toán 6 – 12", "desc": "2–3 buổi/tuần · bám sát chương trình trên lớp, luyện đề theo từng kỳ thi.", "fee": "500.000đ", "featured": False},
        {"name": "Lý – Hóa 8 – 12", "desc": "Học chắc lý thuyết, thí nghiệm minh họa, luyện chuyên đề thi tốt nghiệp.", "fee": "500.000đ", "featured": False},
        {"name": "Ngữ Văn 9 & 12", "desc": "Luyện viết mỗi buổi, chấm chữa chi tiết, ôn trọng tâm thi vào 10 và THPT.", "fee": "450.000đ", "featured": False},
        {"name": "Tiếng Anh phổ thông", "desc": "Ngữ pháp – từ vựng – đề thi, dành cho học sinh lớp 6 – 12.", "fee": "500.000đ", "featured": False},
        {"name": "IELTS 5.0 → 6.5+", "desc": "Lộ trình 4 – 6 tháng, luyện đủ 4 kỹ năng, thi thử hàng tháng có chấm band.", "fee": "800.000đ", "featured": True},
    ],
    # Lịch học: cells theo thứ tự [T2, T3, T4, T5, T6, T7, CN]; mỗi entry = [tên lớp, màu]
    # màu: xanhla | vang | cam | tim | do | xanhduong | hong | trang
    "schedule": {
        "note": "Lịch có thể thay đổi theo tuần — liên hệ trung tâm để biết lịch chính xác.",
        "days": ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"],
        "slots": [
            {"time": "8h00 – 9h30", "cells": [
                [],
                [["Ngữ pháp cơ bản (P2)", "xanhla"]],
                [],
                [["Ngữ pháp cơ bản", "xanhla"]],
                [],
                [["KIDS 2 8h00", "xanhla"], ["KHTN 8 (Ngân P5)", "trang"], ["Lý 11 (Tân P2)", "trang"], ["Lý 12 (Đức P3)", "trang"]],
                [["KIDS 2", "xanhla"], ["Toán 10 - Khoa - P5", "do"], ["AV 7 - Vy - P4", "vang"], ["Toán 8 - Quỳnh - P3", "do"], ["Lý 12 (Đức P3)", "trang"]],
            ]},
            {"time": "09h45 – 11h15", "cells": [
                [],
                [["Ngữ pháp nâng cao (P2)", "xanhla"]],
                [],
                [["Ngữ pháp nâng cao", "xanhla"]],
                [],
                [["KHTN 7 (Ngân P5)", "trang"], ["Hóa 11 (Đức P3)", "trang"], ["KHTN 9 (Tân P2)", "trang"], ["KIDS 1 09h45", "xanhla"]],
                [["AV 8 - Vy", "vang"], ["Toán 11 (Đức P3)", "do"], ["KHTN 9 - Tân - P5", "trang"], ["Toán 7 - Khoa - P4", "trang"], ["KIDS 1", "xanhla"]],
            ]},
            {"time": "13h30 – 15h15", "cells": [
                [], [], [], [], [],
                [["IELTS", "xanhla"]],
                [["IELTS", "xanhla"]],
            ]},
            {"time": "15h30 – 17h00", "cells": [
                [], [], [], [], [],
                [["Toán 11 (Đức P2)", "do"], ["Văn 9 - Thủy (15h00-17h00)", "tim"]],
                [["Văn 9 - Thủy (15h00-17h00)", "tim"]],
            ]},
            {"time": "17h45 – 19h15", "cells": [
                [["AV 10 - Kim", "xanhduong"], ["AV 9 - Vy (P3)", "vang"], ["Toán 12 (Đức P2)", "trang"], ["AV6", "cam"], ["Văn 8 - Thủy", "tim"]],
                [["AV 11 - Thùy Anh", "hong"], ["AV 8 - Vy", "vang"], ["Hóa 12 (Đức P3)", "trang"], ["Lý 10 (Quỳnh P1)", "trang"], ["IELTS", "xanhla"]],
                [["AV 10 - Kim", "xanhduong"], ["AV 9 - Vy", "vang"], ["Toán 12 (Đức P2)", "trang"], ["AV6", "cam"], ["Toán 7 (Khoa P5)", "trang"]],
                [["AV 11 - Thùy Anh", "hong"], ["Hóa 12 (Đức P3)", "trang"], ["KHTN 8 (Ngân P5)", "trang"], ["Văn 7 - Thủy", "tim"]],
                [["AV 10 - Kim", "xanhduong"], ["AV 9 - Vy", "vang"], ["Toán 12 (Đức P2)", "trang"], ["AV6", "cam"]],
                [["AV 11 - Thùy Anh", "hong"], ["AV 8 - Vy", "vang"], ["Toán 6 (Tân P3)", "trang"], ["Lý 10 (Quỳnh P1)", "trang"], ["Toán 7 (Khoa P2)", "trang"]],
                [],
            ]},
            {"time": "19h30 – 21h00", "cells": [
                [["AV 12 - Kim (P3)", "xanhduong"], ["Toán 6 (Tân P3)", "trang"], ["Văn 7 - Thủy", "tim"], ["Toán 9 (Đức P2)", "trang"]],
                [["Toán 11 (Đức P2)", "do"], ["AV 7 - Vy", "vang"], ["Toán 8 (Quỳnh P3)", "do"], ["Toeic", "xanhla"]],
                [["AV 12 - Kim", "xanhduong"], ["Lý 11 (Tân P5)", "trang"], ["Toán 10 (Khoa P4)", "trang"], ["Toán 9 (Đức P2)", "trang"]],
                [["Văn 8 - Thủy", "tim"], ["KHTN 7 (Ngân P5)", "trang"], ["Hóa 11 (Đức P3)", "trang"], ["Toeic", "xanhla"], ["Hóa 10 (V.Anh)", "trang"]],
                [["AV 12 - Kim", "xanhduong"], ["Toán 6 (Tân P3)", "trang"], ["Hóa 10 (V.Anh)", "trang"], ["Toán 9 (Đức P2)", "trang"]],
                [["AV 7 - Vy", "vang"], ["Toán 8 (Quỳnh P3)", "do"], ["Toeic", "xanhla"], ["Toán 10 (Khoa P2)", "trang"]],
                [],
            ]},
        ],
    },
    "achievements": [
        {"image": "/img/hoc_vien.jpg", "caption": "Học viên đạt thành tích cao trong kỳ thi vào 10"},
        {"image": "/img/hoc_vien2.jpg", "caption": "Vinh danh học viên xuất sắc tại trung tâm"},
    ],
    "testimonials": [
        {"quote": "Em mất gốc Toán từ lớp 7, học thầy Đức một năm thì thi vào 10 được 8.5. Thầy giảng chậm, kỹ, bài nào chưa hiểu được hỏi lại thoải mái.", "who": "Minh Anh — học sinh lớp 9, THCS Đông Hòa"},
        {"quote": "Lớp Lý – Hóa học vui mà chắc. Nhờ luyện đề ở trung tâm, em đạt 9.0 Hóa kỳ thi tốt nghiệp vừa rồi.", "who": "Quốc Bảo — học sinh lớp 12, THPT Dĩ An"},
        {"quote": "Cô My sửa từng câu Writing, mỗi tuần đều có bài Speaking 1-1. Sau 4 tháng em đạt IELTS 6.5 đúng mục tiêu.", "who": "Thu Hà — sinh viên năm nhất"},
    ],
}


@app.get("/api/site-content")
async def get_site_content():
    """Nội dung trang chủ — public, merge với mặc định."""
    saved = db.load_config().get("site_content") or {}
    return {**_SITE_CONTENT_DEFAULT, **saved}


@app.post("/api/site-content")
async def save_site_content(request: Request, caller: dict = Depends(require_admin)):
    """Super admin lưu nội dung trang chủ."""
    body = await request.json()
    db.save_config({"site_content": body})
    # Nội dung công khai → mọi tab đang mở đều cần biết, kể cả khách chưa đăng nhập
    # (khách không có stream nên sẽ nhận bản mới ở lần mở trang kế tiếp).
    broadcast({"type": "site.updated"})
    return {"ok": True}


@app.post("/api/site-register")
async def site_register(request: Request):
    """Form đăng ký tư vấn trên trang chủ → thông báo cho super admin."""
    body = await request.json()
    name = (body.get("name") or "").strip()
    phone = (body.get("phone") or "").strip()
    subject = (body.get("subject") or "").strip()
    if not name or not phone:
        return JSONResponse({"error": "Thiếu họ tên hoặc số điện thoại"}, status_code=400)
    for adm in db.get_super_admins():
        _notify({
            "id": _cls_id(), "type": "register",
            "targetUserId": str(adm.get("id")), "classId": None,
            "className": "", "assignmentId": "",
            "title": f"Đăng ký tư vấn mới: {name}",
            "message": f"SĐT: {phone}" + (f" · Quan tâm: {subject}" if subject else ""),
            "createdAt": _now_iso(), "read": False,
        })
    return {"ok": True}


@app.post("/api/admin/super-admins")
async def create_super_admin(request: Request, caller: dict = Depends(require_super_admin)):
    """Tạo tài khoản super_admin mới hoặc nâng cấp user hiện có."""
    body     = await request.json()
    email    = (body.get("email") or "").strip().lower()
    password = (body.get("password") or "").strip()
    name     = (body.get("name") or "Super Admin").strip()

    if not email or not password:
        return JSONResponse({"error": "Thiếu email hoặc mật khẩu."}, status_code=400)
    if len(password) < 6:
        return JSONResponse({"error": "Mật khẩu tối thiểu 6 ký tự."}, status_code=400)

    existing = db.get_user_by_email(email)
    if existing:
        # Nâng cấp user hiện có lên super_admin
        updated = db.update_user_role(str(existing["id"]), "super_admin")
        return {"ok": True, "action": "upgraded", "user": updated}

    # Tạo mới
    new_user = {
        "id":           int(datetime.now(_tz.utc).timestamp() * 1000),
        "email":        email,
        "password":     db.hash_password(password),
        "name":         name,
        "role":         "super_admin",
        "avatar":       name[0].upper() if name else "S",
        "isRegistered": True,
    }
    user = db.add_user(new_user)
    return {"ok": True, "action": "created", "user": user}


@app.get("/api/admin/super-admins")
async def list_super_admins(caller: dict = Depends(require_super_admin)):
    """Danh sách tất cả super_admin."""
    return db.get_super_admins()


@app.delete("/api/admin/super-admins/{user_id}")
async def remove_super_admin(user_id: str, caller: dict = Depends(require_super_admin)):
    """Hạ cấp super_admin xuống giao_vien."""
    updated = db.set_super_admin(user_id, enable=False)
    if not updated:
        return JSONResponse({"error": "Không tìm thấy người dùng."}, status_code=404)
    return {"ok": True, "user": updated}


@app.get("/api/admin/login-attempts")
async def admin_login_attempts(caller: dict = Depends(require_super_admin)):
    """Danh sách IP có lịch sử đăng nhập sai + IP đang bị cấm, cho super_admin theo dõi."""
    return {
        "attempts": db.list_login_attempts(),
        "banned":   db.list_banned_ips(),
    }


@app.post("/api/admin/banned-ips")
async def admin_ban_ip(request: Request, caller: dict = Depends(require_super_admin)):
    """Super_admin cấm thẳng một địa chỉ IP truy cập toàn bộ hệ thống."""
    body = await request.json()
    ip = (body.get("ip") or "").strip()
    if not ip:
        return JSONResponse({"error": "Thiếu địa chỉ IP."}, status_code=400)
    reason = (body.get("reason") or "").strip()
    db.ban_ip(ip, reason=reason, banned_by=caller["id"])
    BANNED_IPS.add(ip)
    return {"ok": True, "ip": ip}


@app.delete("/api/admin/banned-ips/{ip}")
async def admin_unban_ip(ip: str, caller: dict = Depends(require_super_admin)):
    """Super_admin gỡ cấm một địa chỉ IP."""
    db.unban_ip(ip)
    BANNED_IPS.discard(ip)
    return {"ok": True, "ip": ip}


# ─── End Super Admin endpoints ────────────────────────────────────────────────


# ─── User management ──────────────────────────────────────────────────────────


def _issue_session(user: dict) -> dict:
    """Tạo session mới cho user vừa đăng nhập/đăng ký — trả object user (không
    password) kèm field `token` mà client phải gửi lại qua Authorization header."""
    token = secrets.token_urlsafe(32)
    db.create_session(token, user["id"], SESSION_TTL_DAYS)
    return {**{k: v for k, v in user.items() if k != "password"}, "token": token}


@app.post("/api/auth/login")
async def api_login(request: Request):
    ip = _client_ip(request)
    body     = await request.json()
    email    = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    user = db.get_user_by_email(email, pwd=True)
    is_super_admin_login = bool(user and user.get("role") == "super_admin")

    def password_hint():
        if is_super_admin_login or not password:
            return None
        matches = [m for m in db.find_users_by_password_hint(email, password) if m.get("role") != "super_admin"]
        if len(matches) != 1:
            return None
        candidate = (matches[0].get("email") or "").lower()
        typed_local = email.split("@", 1)[0]
        candidate_local = candidate.split("@", 1)[0]
        if not typed_local or not candidate_local:
            return None
        if typed_local not in candidate_local and candidate_local not in typed_local:
            return None
        return candidate
    if is_super_admin_login:
        locked_for = db.get_login_lock_seconds(ip)
        if locked_for > 0:
            return JSONResponse(
                {"error": f"Sai tên tài khoản hoặc mật khẩu. Vui lòng thử lại sau {locked_for} giây."},
                status_code=429,
            )
    # Chặn đăng nhập bằng mật khẩu rỗng (tài khoản Google có password = "")
    if not password:
        failure_type = "wrong_password" if user else "wrong_both"
        locked_for = db.register_login_failure(ip, email, failure_type) if is_super_admin_login else 0
        if locked_for > 0:
            return JSONResponse(
                {"error": "Sai tên tài khoản hoặc mật khẩu. Vui lòng thử lại sau %s giây." % locked_for},
                status_code=429,
            )
        hint = password_hint()
        error_message = "Sai tên tài khoản hoặc mật khẩu." if is_super_admin_login else (f"Sai tên tài khoản. Tài khoản đúng của bạn là {hint}." if hint else ("Sai mật khẩu." if user else "Sai tên tài khoản và mật khẩu."))
        return JSONResponse({"error": error_message}, status_code=401)
    if not user or not db.verify_password(password, user.get("password") or ""):
        failure_type = "wrong_password" if user else "wrong_both"
        locked_for = db.register_login_failure(ip, email, failure_type) if is_super_admin_login else 0
        if locked_for > 0:
            return JSONResponse({"error": f"Sai tên tài khoản hoặc mật khẩu. Vui lòng thử lại sau {locked_for} giây."}, status_code=429)
        hint = password_hint()
        error_message = "Sai tên tài khoản hoặc mật khẩu." if is_super_admin_login else (f"Sai tên tài khoản. Tài khoản đúng của bạn là {hint}." if hint else ("Sai mật khẩu." if user else "Sai tên tài khoản và mật khẩu."))
        return JSONResponse({"error": error_message}, status_code=401)
    # Đăng nhập thành công → xoá lịch sử nhập sai của IP này
    db.clear_login_attempts(ip)
    # Bản ghi cũ còn plaintext → nâng cấp sang hash ngay khi đăng nhập thành công
    if not db.is_hashed(user.get("password") or ""):
        try:
            db.update_user_password(str(user["id"]), db.hash_password(password))
        except Exception:
            pass
    return _issue_session(user)


GOOGLE_CLIENT_ID = "397583765451-5i31p5rc3dk9ug7ld4c0qpd8nclu3d1g.apps.googleusercontent.com"

@app.post("/api/auth/google")
async def api_auth_google(request: Request):
    body = await request.json()
    token = (body.get("id_token") or "").strip()

    if not token:
        return JSONResponse({"error": "Thiếu id_token."}, status_code=400)

    # 1. Verify token với Google
    try:
        idinfo = id_token.verify_oauth2_token(
            token,
            google_requests.Request(),
            GOOGLE_CLIENT_ID
        )
    except ValueError as e:
        return JSONResponse({"error": f"Token không hợp lệ: {str(e)}"}, status_code=401)

    # 2. Lấy thông tin user từ token đã verify
    google_id = idinfo["sub"]          # unique ID của Google user
    email     = idinfo["email"].lower()
    name      = idinfo.get("name", "")
    avatar    = idinfo.get("picture", "")

    # 3. Tìm hoặc tạo user trong DB
    user = db.get_user_by_email(email)
    if not user:
        new_uid = int(datetime.now(_tz.utc).timestamp() * 1000)
        user = db.add_user({
            "id": new_uid, "email": email, "name": name,
            "avatar": avatar if avatar else (name[0].upper() if name else "?"),
            "password": "", "role": "khach", "isRegistered": True,
        })
    elif not user.get("google_id"):
        # Email đã tồn tại nhưng chưa liên kết Google → liên kết
        db.update_user(user["id"], {"google_id": google_id, "avatar": avatar})

    # 4. Trả về user (bỏ password) kèm session token — tài khoản Google chưa có
    # khối lớp thì báo cho client biết để hỏi thêm họ tên + lớp trước khi vào trang chủ
    result = _issue_session(user)
    result["needsProfile"] = user.get("role") in ("khach", "hoc_sinh") and not user.get("grade")
    return result




@app.post("/api/auth/register")
async def api_register(request: Request):
    body     = await request.json()
    name     = (body.get("name") or "").strip()
    email    = (body.get("email") or "").strip().lower()
    password = (body.get("password") or "")
    if not name or not email or not password:
        return JSONResponse({"error": "Thiếu thông tin bắt buộc."}, status_code=400)
    if db.get_user_by_email(email):
        return JSONResponse({"error": "Email này đã được sử dụng."}, status_code=409)
    new_user = {
        "id":           int(datetime.now(_tz.utc).timestamp() * 1000),
        "email":        email,
        "password":     db.hash_password(password),
        "name":         name,
        "role":         "khach",
        "avatar":       name[0].upper() if name else "?",
        "grade":        (body.get("grade") or "").strip() or None,   # cấp độ (khối lớp)
        "isRegistered": True,
    }
    user = db.add_user(new_user)
    return _issue_session(user)


@app.post("/api/auth/logout")
async def api_logout(request: Request):
    """Đăng xuất: huỷ session hiện tại. Luôn trả ok — logout không có token
    hợp lệ (đã hết hạn/đã xoá rồi) không phải lỗi cần báo cho client."""
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        db.delete_session(auth[7:].strip())
    return {"ok": True}


@app.get("/api/auth/me")
async def api_get_me(user: dict = Depends(require_auth)):
    """Thông tin user hiện tại — suy ra từ session token, không còn nhận userId
    tự khai từ client (trước đây cho phép xem profile của bất kỳ ai)."""
    return user


@app.put("/api/auth/profile")
async def api_update_profile(request: Request, user: dict = Depends(require_auth)):
    """Người dùng tự cập nhật hồ sơ của mình (họ tên, khối lớp) — dùng để hoàn
    tất thông tin ngay sau khi đăng nhập bằng Google, vốn chỉ có sẵn tên."""
    body = await request.json()
    fields = {}
    if "name" in body:
        name = (body.get("name") or "").strip()
        if not name:
            return JSONResponse({"error": "Vui lòng nhập họ tên."}, status_code=400)
        fields["name"] = name
    if "grade" in body:
        grade = (body.get("grade") or "").strip()
        fields["grade"] = grade or None
    if not fields:
        return JSONResponse({"error": "Không có thông tin để cập nhật."}, status_code=400)
    updated = db.update_user(user["id"], fields)
    if not updated:
        return JSONResponse({"error": "Không tìm thấy người dùng."}, status_code=404)
    return updated


@app.put("/api/auth/change-password")
async def api_change_password(request: Request, user: dict = Depends(require_auth)):
    """Người dùng tự đổi mật khẩu — yêu cầu xác nhận đúng mật khẩu hiện tại.
    Tài khoản chỉ đăng nhập bằng Google (chưa từng đặt mật khẩu) không đổi được theo đường này."""
    body             = await request.json()
    current_password = body.get("currentPassword") or ""
    new_password      = body.get("newPassword") or ""
    if len(new_password) < 6:
        return JSONResponse({"error": "Mật khẩu mới phải có ít nhất 6 ký tự."}, status_code=400)
    full = db.get_user_by_id(str(user["id"]), pwd=True)
    if not full or not full.get("password"):
        return JSONResponse({"error": "Tài khoản này đăng nhập bằng Google, không thể đổi mật khẩu."}, status_code=400)
    if not db.verify_password(current_password, full["password"]):
        return JSONResponse({"error": "Mật khẩu hiện tại không đúng."}, status_code=401)
    db.update_user_password(str(user["id"]), db.hash_password(new_password))
    return {"ok": True}


@app.get("/api/admin/users")
async def admin_list_users(caller: dict = Depends(require_admin)):
    """Admin xem toàn bộ người dùng (không trả password)."""
    return db.load_users()


@app.get("/api/users/search")
async def search_users(q: str = "", role: str = "", grade: str = "", caller: dict = Depends(require_auth)):
    """Tìm kiếm người dùng theo query, role & cấp độ (grade) — giáo viên dùng để
    thêm học sinh/đồng giáo viên vào lớp, nên chỉ cần đăng nhập, không cần admin."""
    return db.search_users(q=q.strip(), role=role, grade=grade)


@app.put("/api/admin/users/{user_id}/role")
async def admin_update_user_role(user_id: str, request: Request, caller: dict = Depends(require_super_admin)):
    body     = await request.json()
    new_role = body.get("role")
    if not new_role:
        return JSONResponse({"error": "Thiếu role."}, status_code=400)
    updated = db.update_user_role(user_id, new_role)
    if not updated:
        return JSONResponse({"error": "Không tìm thấy người dùng."}, status_code=404)
    return updated


@app.put("/api/admin/users/{user_id}/grade")
async def admin_update_user_grade(user_id: str, request: Request, caller: dict = Depends(require_admin)):
    """Admin sửa cấp độ lớp (khối) của người dùng. Gửi grade='' hoặc null để bỏ."""
    body = await request.json()
    raw = body.get("grade")
    grade = (str(raw).strip() or None) if raw not in (None, "") else None
    updated = db.update_user(user_id, {"grade": grade})
    if not updated:
        return JSONResponse({"error": "Không tìm thấy người dùng."}, status_code=404)
    return updated


@app.delete("/api/admin/users/{user_id}")
async def admin_delete_user(user_id: str, caller: dict = Depends(require_admin)):
    if not db.delete_user(user_id):
        return JSONResponse({"error": "Không tìm thấy người dùng."}, status_code=404)
    return {"ok": True}


@app.put("/api/admin/users/{user_id}/password")
async def admin_reset_user_password(user_id: str, request: Request, caller: dict = Depends(require_super_admin)):
    body         = await request.json()
    new_password = (body.get("password") or "").strip()
    if len(new_password) < 6:
        return JSONResponse({"error": "Mật khẩu tối thiểu 6 ký tự."}, status_code=400)
    if not db.update_user_password(user_id, db.hash_password(new_password)):
        return JSONResponse({"error": "Không tìm thấy người dùng."}, status_code=404)
    return {"ok": True}


# ─── End User management ──────────────────────────────────────────────────────


# ─── Class management ─────────────────────────────────────────────────────────

def _cls_id() -> str:
    return ''.join(_random.choices(_string.ascii_lowercase + _string.digits, k=8))

def _join_code() -> str:
    return ''.join(_random.choices(_string.ascii_uppercase + _string.digits, k=6))

def _now_iso() -> str:
    return datetime.now(_tz.utc).isoformat()


def _migrate_split_multisubject_classes() -> None:
    """Mỗi lớp = 1 khối + 1 môn. Lớp đa môn cũ (subjects > 1) được TÁCH thành nhiều
    lớp 1-môn: lớp gốc giữ môn đầu (s0), mỗi môn còn lại tạo lớp mới (id + mã join
    riêng) và chuyển members/assignments/documents thuộc môn đó sang. Idempotent:
    khi mọi lớp đã ≤ 1 môn thì không làm gì. Lớp cũ chưa gán môn (subjects rỗng) giữ nguyên."""
    try:
        classes = db.list_all_classes()
    except Exception as e:
        print(f"[DB] Bỏ qua tách lớp đa môn (không đọc được lớp): {e}")
        return
    n_split = 0
    for cls in classes:
        subs = [s for s in (cls.get("subjects") or []) if s]
        if len(subs) <= 1:
            continue
        s0, rest = subs[0], subs[1:]

        def _belongs(item, subj):
            return (item.get("subject") or None) == subj

        # Tạo lớp mới cho từng môn phụ (s1..sn), chuyển nội dung của môn đó sang.
        for si in rest:
            new_id = _cls_id()
            new_cls = {
                "id": new_id,
                "name": f"{cls.get('name', '')} · {si}",
                "description": cls.get("description", ""),
                "subject": si, "subjects": [si],
                "grade": cls.get("grade"),
                "teacherId": cls.get("teacherId"), "teacherName": cls.get("teacherName", ""),
                "createdAt": cls.get("createdAt") or _now_iso(),
                "joinCode": _join_code(), "joinPassword": cls.get("joinPassword"),
                "members":     [m for m in (cls.get("members") or [])     if _belongs(m, si)],
                "assignments": [a for a in (cls.get("assignments") or []) if _belongs(a, si)],
                "documents":   [d for d in (cls.get("documents") or [])   if _belongs(d, si)],
            }
            db.upsert_class(new_id, new_cls)
            n_split += 1

        # Lớp gốc giữ môn đầu s0: nội dung thuộc s0 hoặc chưa gán môn (quy về môn chính).
        keep_subj = lambda x: (x.get("subject") or None) in (None, s0)
        cls["subject"] = s0
        cls["subjects"] = [s0]
        cls["members"]     = [m for m in (cls.get("members") or [])     if keep_subj(m)]
        cls["assignments"] = [a for a in (cls.get("assignments") or []) if keep_subj(a)]
        cls["documents"]   = [d for d in (cls.get("documents") or [])   if keep_subj(d)]
        db.upsert_class(cls["id"], cls)

    if n_split:
        print(f"[DB] Tách lớp đa môn → tạo thêm {n_split} lớp 1-môn")


@app.post("/api/classes")
async def create_class_endpoint(request: Request, caller: dict = Depends(require_auth)):
    body = await request.json()
    cid = _cls_id()
    # Mỗi lớp = 1 khối + ĐÚNG 1 môn. Nhận `subject`; chấp nhận `subjects[]` từ client
    # cũ nhưng chỉ lấy môn đầu tiên. Luôn giữ subjects = [subject] cho các helper lọc.
    subject = body.get("subject")
    if not subject:
        subs = body.get("subjects")
        subject = next((s for s in subs if s), None) if isinstance(subs, list) else None
    subjects = [subject] if subject else []
    cls = {
        "id": cid, "name": body.get("name", ""),
        "description": body.get("description", ""),
        "subject": subject,                                # môn của lớp (toan|ly|hoa|anh|van|khac)
        "grade": (body.get("grade") or "").strip() or None,  # cấp độ (khối lớp)
        "subjects": subjects,                              # = [subject] để tương thích helper lọc
        "teacherId": caller["id"], "teacherName": caller.get("name", ""),
        "createdAt": body.get("createdAt", _now_iso()),
        "joinCode": _join_code(), "joinPassword": body.get("joinPassword") or None,
        "members": [], "assignments": [], "documents": [],
        "schedule": body.get("schedule") or [], "settings": body.get("settings") or {},
    }
    db.upsert_class(cid, cls)
    return cls


def _is_class_teacher(cls: dict, user_id) -> bool:
    """True nếu user_id là giáo viên chính, giáo viên phụ (co-teacher) của lớp,
    hoặc admin/super_admin (được quản lý mọi lớp)."""
    if not user_id:
        return False
    uid = str(user_id)
    if str(cls.get("teacherId")) == uid:
        return True
    if any(str(ct.get("userId")) == uid for ct in cls.get("coTeachers") or []):
        return True
    viewer = db.get_user_by_id(uid)
    return (viewer or {}).get("role") in ("admin", "super_admin")


def _class_teacher_ids(cls: dict) -> list:
    """Giáo viên chính + giáo viên phụ của lớp (dùng để chọn người nhận sự kiện realtime)."""
    ids = [cls.get("teacherId")] + [ct.get("userId") for ct in cls.get("coTeachers") or []]
    return [str(i) for i in ids if i]


def _class_audience(cls: dict) -> list:
    """Mọi người cần biết khi lớp có thay đổi: giáo viên + toàn bộ học sinh.
    Admin/super_admin không nằm trong đây — họ không phải thành viên lớp, và đã có
    lưới an toàn (refetch khi quay lại tab) ở phía client lo."""
    members = [str(m.get("userId")) for m in cls.get("members") or [] if m.get("userId")]
    return _class_teacher_ids(cls) + members


def _sanitize_class(cls: dict) -> dict:
    """Bản trả về cho HỌC SINH: không lộ mật khẩu tham gia lớp."""
    out = dict(cls)
    out["joinPassword"] = None
    out["hasJoinPassword"] = bool(cls.get("joinPassword"))
    return out


@app.get("/api/classes")
async def list_classes(teacherId: str = None, studentId: str = None, email: str = None,
                        viewAll: bool = False, viewerId: str = None,
                        caller: dict = Depends(require_auth)):
    """teacherId/studentId/viewerId chỉ còn dùng như CỜ chọn chế độ xem (giá trị bị
    bỏ qua) — danh tính thật luôn lấy từ session, tránh client tự khai ID của người khác."""
    if viewAll:
        # Chỉ super_admin mới được xem TOÀN BỘ lớp trong hệ thống.
        if caller.get("role") != "super_admin":
            return []
        return db.list_all_classes()
    if teacherId:
        return db.list_classes_by_teacher_or_coteacher(caller["id"])
    if studentId:
        return [_sanitize_class(c) for c in db.list_classes_by_student(caller["id"], caller.get("email"))]
    return []


@app.get("/api/students/pending")
async def student_pending(caller: dict = Depends(require_auth)):
    """
    Danh sách bài/đề HỌC SINH CHƯA HOÀN THÀNH, tính trực tiếp từ DB:
      - Bài tập nộp file: chưa nộp & chưa quá hạn.
      - Đề thi: chưa làm lần nào (đếm bài nộp của ĐỀ theo lớp) & chưa đóng.
    Luôn tính cho CHÍNH người gọi (suy từ session), không nhận studentId tự khai.
    """
    student_id = caller["id"]
    email = caller.get("email")

    now = datetime.now(_tz.utc)

    def _parse(iso):
        try:
            return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        except Exception:
            return None

    items = []
    subs_cache = {}   # examId -> submissions (tránh query lặp)
    for cls in db.list_classes_by_student(student_id, email):
        cid = cls.get("id")
        primary = cls.get("subject") or (cls.get("subjects") or [None])[0]
        # Môn học sinh THỰC SỰ còn đăng ký trong lớp này — lớp có thể dạy nhiều môn,
        # thành viên cũ chưa gắn subject quy về môn chính. Thiếu lọc này khiến bài tập
        # của môn học sinh đã rời (vd. sau khi đổi môn/chuyển lớp) vẫn hiện là "sắp đến hạn".
        enrolled_subjects = {
            (m.get("subject") or primary) for m in cls.get("members", [])
            if str(m.get("userId")) == str(student_id)
        }
        asgns = cls.get("assignments", [])
        for a in asgns:
            asgn_subject = a.get("subject") or primary
            if enrolled_subjects and asgn_subject not in enrolled_subjects:
                continue                                  # bài của môn học sinh không còn học
            close = _parse(a.get("closeTime") or a.get("dueDate"))
            if a.get("examId"):
                if close and now > close:
                    continue                                  # đã đóng
                eid = a["examId"]
                if eid not in subs_cache:
                    subs_cache[eid] = db.get_submissions(eid)
                # Đếm theo TỪNG LẦN GIAO BÀI — cùng một đề giao 2 lần là 2 bài khác nhau
                legacy_owner = _legacy_owner_id(_asgn_candidates(cls, eid))
                used = sum(
                    1 for s in subs_cache[eid]
                    if str(s.get("studentId")) == str(student_id)
                    and str(s.get("classId")) == str(cid)
                    and _sub_belongs_to_asgn(s, a.get("id"), legacy_owner)
                )
                if used > 0:
                    continue                                  # đã làm rồi
            else:
                if any(str(s.get("studentId")) == str(student_id) for s in a.get("submissions", [])):
                    continue                                  # đã nộp file
                if close and now > close:
                    continue                                  # quá hạn
            items.append({
                "classId": cid, "className": cls.get("name", ""),
                "assignmentId": a.get("id"), "title": a.get("title", ""),
                "kind": a.get("kind") or ("exam" if a.get("examId") else "homework"),
                "examId": a.get("examId"),
                "dueDate": a.get("closeTime") or a.get("dueDate"),
                "openTime": a.get("openTime"),
            })

    # Khử trùng phòng khi dữ liệu cũ có bản ghi lặp (vd. lớp từng bị "giao" cùng một
    # bài 2 lần) — một bài (classId, assignmentId) chỉ nên xuất hiện đúng 1 lần.
    seen = set()
    deduped = []
    for it in items:
        key = (it["classId"], it["assignmentId"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(it)
    deduped.sort(key=lambda x: x.get("dueDate") or "")
    return {"count": len(deduped), "items": deduped}


# Must come before /{cls_id} to avoid ambiguity
@app.post("/api/classes/join")
async def join_class_by_code(request: Request, caller: dict = Depends(require_auth)):
    body = await request.json()
    code = (body.get("code") or "").strip().upper()
    password = body.get("password") or None
    uid, uname, uemail = caller["id"], caller.get("name", ""), caller.get("email", "")
    cls = db.get_class_by_code(code)
    if not cls:
        return JSONResponse({"error": "Mã lớp không hợp lệ."}, status_code=404)
    if _is_class_teacher(cls, uid):
        return JSONResponse({"error": "Bạn là giáo viên của lớp này, không thể tham gia với tư cách học sinh."}, status_code=403)
    if caller.get("role") == "giao_vien":
        return JSONResponse({"error": "Tài khoản giáo viên không thể tham gia lớp khác với tư cách học sinh."}, status_code=403)
    if cls.get("joinPassword") and cls["joinPassword"] != password:
        return JSONResponse({"error": "Sai mật khẩu."}, status_code=401)
    em = (uemail or "").strip().lower()

    # Chặn theo cấp độ: chỉ học sinh cùng cấp độ với lớp mới được tham gia.
    stu_grade = caller.get("grade")
    if cls.get("grade") and stu_grade and str(stu_grade) != str(cls.get("grade")):
        return JSONResponse(
            {"error": f"Lớp này dành cho học sinh cấp độ Lớp {cls.get('grade')}. Bạn không thể tham gia."},
            status_code=403)

    # Mỗi lớp chỉ 1 môn → học sinh vào thẳng môn của lớp (không cần chọn).
    cls_subject = cls.get("subject") or next((s for s in (cls.get("subjects") or []) if s), None)
    want = [cls_subject]   # None với lớp cũ chưa gán môn → một thành viên chung

    joined = []

    def mutate(c):
        members = c.get("members", [])
        for subj in want:
            already = any(
                (str(m.get("userId")) == str(uid)
                 or (em and (m.get("email") or "").strip().lower() == em))
                and (m.get("subject") or None) == (subj or None)
                for m in members)
            if already:
                continue
            members.append({"userId": uid, "name": uname, "email": uemail,
                            "subject": subj, "addedAt": _now_iso()})
            joined.append(subj)
        c["members"] = members
        if not joined:
            return False   # không có gì mới để tham gia
    updated = db.update_class_atomic(cls["id"], mutate)
    publish(_class_teacher_ids(updated or cls) + [caller["id"]],
            {"type": "class.membership", "classId": cls["id"]})
    return {"ok": True, "classId": cls["id"], "className": cls["name"], "subjects": joined}


@app.get("/api/classes/by-code/{code}")
async def get_class_by_code_endpoint(code: str):
    """Xem sơ bộ lớp theo mã (cho học sinh chọn môn trước khi tham gia).
    Không lộ mật khẩu/danh sách thành viên."""
    cls = db.get_class_by_code((code or "").strip().upper())
    if not cls:
        return JSONResponse({"error": "Mã lớp không hợp lệ."}, status_code=404)
    subject = cls.get("subject") or next((s for s in (cls.get("subjects") or []) if s), None)
    return {
        "id": cls["id"], "name": cls.get("name", ""),
        "teacherName": cls.get("teacherName", ""),
        "grade": cls.get("grade"),
        "subject": subject,                       # môn của lớp (mỗi lớp 1 môn)
        "subjects": [subject] if subject else [],  # tương thích client cũ
        "hasJoinPassword": bool(cls.get("joinPassword")),
    }


@app.get("/api/classes/{cls_id}")
async def get_class_endpoint(cls_id: str):
    cls = db.get_class(cls_id)
    if not cls: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    # Endpoint này phục vụ trang lớp của HỌC SINH → ẩn mật khẩu tham gia.
    # (Giáo viên lấy lớp của mình qua /api/classes?teacherId=... nên vẫn đủ thông tin.)
    return _sanitize_class(cls)


@app.put("/api/classes/{cls_id}")
async def update_class_endpoint(cls_id: str, request: Request, caller: dict = Depends(require_auth)):
    body = await request.json()
    cls0 = db.get_class(cls_id)
    if not cls0:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền sửa lớp này"}, status_code=403)

    def mutate(cls):
        for k in ("name", "description", "joinPassword", "grade", "schedule", "settings"):
            if k in body: cls[k] = body[k]
        # Mỗi lớp 1 môn: ưu tiên `subject`; nếu client cũ gửi `subjects[]` thì lấy môn đầu.
        if "subject" in body:
            subj = body["subject"] or None
        elif "subjects" in body:
            subj = next((s for s in (body.get("subjects") or []) if s), None)
        else:
            subj = "__keep__"
        if subj != "__keep__":
            cls["subject"] = subj
            cls["subjects"] = [subj] if subj else []
    cls = db.update_class_atomic(cls_id, mutate)
    if not cls: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    return cls


@app.delete("/api/classes/{cls_id}")
async def delete_class_endpoint(cls_id: str, caller: dict = Depends(require_auth)):
    cls0 = db.get_class(cls_id)
    if not cls0:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền xóa lớp này"}, status_code=403)
    if not db.delete_class(cls_id):
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    return {"ok": True}


@app.post("/api/classes/{cls_id}/members")
async def add_member_endpoint(cls_id: str, request: Request, caller: dict = Depends(require_auth)):
    body = await request.json()
    em = (body.get("email") or "").strip().lower()
    subject = body.get("subject") or None   # thêm học sinh THEO MÔN
    err = {}

    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền thêm học sinh vào lớp này"}, status_code=403)

    target_user = db.get_user_by_id(body.get("userId")) if body.get("userId") is not None else None
    if (target_user or {}).get("role") == "giao_vien":
        return JSONResponse(
            {"error": "Không thể thêm tài khoản giáo viên vào lớp với tư cách học sinh."},
            status_code=403)

    # Chặn theo cấp độ: chỉ thêm học sinh cùng cấp độ với lớp.
    if cls0.get("grade"):
        stu_grade = (target_user or {}).get("grade")
        if not stu_grade or str(stu_grade) != str(cls0.get("grade")):
            return JSONResponse(
                {"error": f"Chỉ thêm được học sinh cấp độ Lớp {cls0.get('grade')} vào lớp này."},
                status_code=403)

    def mutate(cls):
        if _is_class_teacher(cls, body.get("userId")):
            err["msg"] = "Không thể thêm giáo viên của lớp vào danh sách học sinh."
            return False
        members = cls.get("members", [])
        # Trùng khi cùng học sinh VÀ cùng môn (một học sinh có thể học nhiều môn).
        if any((str(m.get("userId")) == str(body.get("userId"))
                or (em and (m.get("email") or "").strip().lower() == em))
               and (m.get("subject") or None) == subject
               for m in members):
            return False
        members.append({"userId": body.get("userId"), "name": body.get("name", ""),
                        "email": body.get("email", ""), "subject": subject,
                        "addedAt": _now_iso()})
        cls["members"] = members
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if err: return JSONResponse({"error": err["msg"]}, status_code=403)
    publish(_class_teacher_ids(cls) + [body.get("userId")],
            {"type": "class.membership", "classId": cls_id})
    return {"ok": True}


@app.delete("/api/classes/{cls_id}/members/{user_id}")
async def remove_member_endpoint(cls_id: str, user_id: str, subject: str = None,
                                  caller: dict = Depends(require_auth)):
    """Xoá học sinh khỏi lớp. Có `subject` → chỉ xoá khỏi MÔN đó;
    không có → xoá khỏi toàn bộ lớp (mọi môn).
    Dọn kèm tiến độ trong (các) môn bị xoá: bài nộp đề thi, bài nộp homework/
    speaking, và — nếu học sinh không còn thuộc lớp qua môn nào khác — lịch sử
    điểm danh. Tránh để lại tiến độ "mồ côi" sau khi gỡ khỏi lớp."""
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền xóa thành viên khỏi lớp này"}, status_code=403)
    subj = subject or None
    scope = {}
    def mutate(cls):
        default_subj = cls.get("subject") or None
        def keep(m):
            if str(m.get("userId")) != user_id:
                return True
            if subj is None:
                return False   # xoá khỏi mọi môn
            # Thành viên thêm trước khi có tính năng gắn môn (không có "subject")
            # được coi là thuộc môn mặc định của lớp, tránh bị kẹt không xoá được.
            m_subj = m.get("subject") or default_subj
            return m_subj != subj
        cls["members"] = [m for m in cls.get("members", []) if keep(m)]
        scope["still_enrolled"] = any(str(m.get("userId")) == user_id for m in cls["members"])
        scope["asgn_ids"] = []
        for asgn in cls.get("assignments", []):
            asgn_subj = asgn.get("subject") or default_subj
            if subj is not None and asgn_subj != subj:
                continue   # gỡ theo môn: không đụng dữ liệu của môn khác
            scope["asgn_ids"].append(asgn.get("id"))
            asgn["submissions"] = [s for s in asgn.get("submissions", [])
                                    if str(s.get("studentId")) != user_id]
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    db.delete_class_submissions_for_student(
        cls_id, user_id, assignment_ids=(None if subj is None else scope["asgn_ids"]))
    if not scope["still_enrolled"]:
        db.delete_class_attendance_for_student(cls_id, user_id)
    # Gửi cả cho học sinh vừa bị gỡ: tab của em ấy phải cập nhật ngay, không hiển
    # thị tiếp một lớp mình không còn thuộc về.
    publish(_class_teacher_ids(cls) + [user_id],
            {"type": "class.membership", "classId": cls_id})
    return {"ok": True}


@app.patch("/api/classes/{cls_id}/members/{user_id}")
async def update_member_endpoint(cls_id: str, user_id: str, request: Request, subject: str = None,
                                  caller: dict = Depends(require_auth)):
    """Giáo viên gán/sửa nhãn phân loại học sinh (vd. speakingLevel: 'yeu'|'on' cho IELTS Speaking)."""
    body = await request.json()
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền sửa thành viên của lớp này"}, status_code=403)
    subj = subject or None
    err = {}
    def mutate(cls):
        primary = cls.get("subject") or (cls.get("subjects") or [None])[0]
        target_subj = subj or primary
        target = next((m for m in cls.get("members", [])
                       if str(m.get("userId")) == user_id and (m.get("subject") or primary) == target_subj), None)
        if not target:
            err["msg"] = "Không tìm thấy học sinh trong lớp"
            return False
        if "speakingLevel" in body:
            target["speakingLevel"] = body.get("speakingLevel") if body.get("speakingLevel") in ("yeu", "on") else None
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if err: return JSONResponse({"error": err["msg"]}, status_code=404)
    return {"ok": True}


@app.post("/api/classes/{cls_id}/co-teachers")
async def add_co_teacher_endpoint(cls_id: str, request: Request, caller: dict = Depends(require_admin)):
    body = await request.json()
    uid = body.get("userId")

    def mutate(cls):
        if str(cls.get("teacherId")) == str(uid):
            return False   # đã là giáo viên chính, không thêm trùng
        co_teachers = cls.get("coTeachers", [])
        if any(str(ct.get("userId")) == str(uid) for ct in co_teachers):
            return False   # đã có rồi
        co_teachers.append({"userId": uid, "name": body.get("name", ""), "addedAt": _now_iso()})
        cls["coTeachers"] = co_teachers
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    return {"ok": True}


@app.delete("/api/classes/{cls_id}/co-teachers/{user_id}")
async def remove_co_teacher_endpoint(cls_id: str, user_id: str, caller: dict = Depends(require_admin)):
    def mutate(cls):
        cls["coTeachers"] = [ct for ct in cls.get("coTeachers", []) if str(ct.get("userId")) != user_id]
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    return {"ok": True}


@app.get("/api/classes/{cls_id}/exams")
async def class_exams_endpoint(cls_id: str, teacherId: str = None, caller: dict = Depends(require_auth)):
    """Đề thi thuộc lớp này — mọi giáo viên (chính hoặc co-teacher) của lớp tạo
    ra đều nằm trong danh sách; lớp khác không thấy. Dùng cho tab 'Đề thi' và
    dropdown 'Giao đề thi'."""
    cls = db.get_class(cls_id)
    if not cls:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls, caller["id"]):
        return JSONResponse({"error": "Không có quyền xem đề thi của lớp này"}, status_code=403)
    return db.load_exams_by_class(cls_id)


@app.post("/api/classes/{cls_id}/assignments")
async def add_assignment_endpoint(cls_id: str, request: Request, caller: dict = Depends(require_auth)):
    body = await request.json()
    cls_check = db.get_class(cls_id)
    if not cls_check:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls_check, caller["id"]):
        return JSONResponse({"error": "Không có quyền giao bài/đề trong lớp này"}, status_code=403)
    exam_id   = body.get("examId") or None
    open_time = body.get("openTime")
    close_time = body.get("closeTime") or body.get("dueDate")
    try:
        max_attempts = int(body.get("maxAttempts")) if body.get("maxAttempts") else None
        if max_attempts is not None and max_attempts < 1:
            max_attempts = None
    except (TypeError, ValueError):
        max_attempts = None
    score_mode = body.get("scoreMode") if body.get("scoreMode") in ("highest", "average", "latest") else "highest"
    speaking_task = bool(body.get("speakingTask"))
    speaking_in = body.get("speaking") or {}
    asgn = {
        "id": _cls_id(), "title": body.get("title", ""),
        "description": body.get("description", ""),
        "subject": body.get("subject") or None,   # bài tập/đề thi gắn với một môn của lớp
        # dueDate giữ cho tương thích cũ; với đề thi nó = closeTime
        "dueDate": close_time or body.get("dueDate"),
        "examId": exam_id,
        "kind": "exam" if exam_id else ("speaking" if speaking_task else "homework"),
        "openTime": open_time,
        "closeTime": close_time,
        "duration": body.get("duration"),
        "maxAttempts": max_attempts,     # số lần làm tối đa (None = không giới hạn)
        "scoreMode": score_mode,         # highest | average | latest
        "lockScreen": bool(body.get("lockScreen", False)),   # khóa màn hình chống gian lận
        "shuffleQuestions": bool(body.get("shuffleQuestions", False)),  # trộn thứ tự câu hỏi/đáp án theo học sinh
        # IELTS Writing (lớp Tiếng Anh): part 1 ↔ task1, part 2 ↔ task2, None = không chấm AI
        "writingTask": None if speaking_task else (body.get("writingTask") if body.get("writingTask") in ("task1", "task2") else None),
        # Chấm bài nói cũ (lớp Tiếng Anh): học sinh nộp audio → AI chấm ngữ pháp/từ vựng
        "listeningTask": False if speaking_task else bool(body.get("listeningTask")),
        # IELTS Speaking — CÙNG một danh sách câu hỏi dùng cho cả 2 hình thức trả lời:
        # Task 1 (nộp docx được AI sửa + đọc mẫu, mọi học sinh) và Task 2 (nói, đối
        # chiếu docx — chỉ học sinh nhãn "on").
        "speaking": {
            "questions": [str(q).strip() for q in (speaking_in.get("questions") or []) if str(q).strip()],
        } if speaking_task else None,
        "attachments": body.get("attachments", []),
        "createdAt": _now_iso(), "submissions": [],
    }
    def mutate(cls):
        cls.setdefault("assignments", []).append(asgn)
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    # Chỉ báo cho học sinh ĐĂNG KÝ ĐÚNG MÔN của bài tập (tránh trùng nếu học nhiều môn).
    # Mục/thành viên cũ chưa gắn subject quy về môn chính của lớp.
    primary = cls.get("subject") or (cls.get("subjects") or [None])[0]
    asgn_subject = asgn.get("subject") or primary
    notified = set()
    for m in cls.get("members", []):
        if asgn_subject and (m.get("subject") or primary) != asgn_subject:
            continue
        muid = str(m.get("userId"))
        if muid in notified:
            continue
        notified.add(muid)
        _notify({
            "id": _cls_id(), "type": "assignment",
            "targetUserId": muid, "classId": cls_id,
            "className": cls.get("name", ""), "assignmentId": asgn["id"],
            "title": f"Bài tập mới: {asgn['title']}",
            "message": f"Lớp {cls.get('name','')} vừa giao bài tập mới. Hạn nộp: {asgn.get('dueDate','')}",
            "createdAt": _now_iso(), "read": False,
        })
    publish(_class_audience(cls), {"type": "assignment.new", "classId": cls_id})
    return asgn


@app.get("/api/classes/{cls_id}/exam-window/{exam_id}")
async def get_class_exam_window(cls_id: str, exam_id: str, studentId: str = None,
                                email: str = None, assignmentId: str = None,
                                caller: Optional[dict] = Depends(get_current_user)):
    """
    Trả về cửa sổ thời gian (mở/đóng) của một ĐỀ THI được giao trong lớp,
    để trang làm bài giới hạn theo lớp thay vì theo link công khai.
    assignmentId có giá trị → lấy đúng lần giao bài đó (một đề có thể giao nhiều lần).
    Có đăng nhập → danh tính lấy từ session (bỏ qua studentId/email tự khai).
    """
    if caller:
        studentId, email = caller["id"], caller.get("email")
    cls = db.get_class(cls_id)
    if not cls:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)

    is_member = _is_class_member(cls, studentId, email) if studentId is not None else None

    # Học sinh không (còn) thuộc lớp → KHÔNG cấp cửa sổ làm bài của lớp.
    if studentId is not None and not is_member:
        return {"assigned": False, "isMember": False, "className": cls.get("name", "")}

    # Có thể có nhiều lần giao cùng một đề → chọn lần phù hợp nhất:
    #   đang mở > sắp mở (gần nhất) > đã đóng (mới nhất).
    now = datetime.now(_tz.utc)

    def _parse(iso):
        try:
            return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        except Exception:
            return None

    def _rank(a):
        op = _parse(a.get("openTime"))
        cl = _parse(a.get("closeTime") or a.get("dueDate"))
        created = a.get("createdAt") or ""
        if (op is None or op <= now) and (cl is None or now <= cl):
            return (3, created)                       # đang mở
        if op is not None and now < op:
            return (2, -(op.timestamp()))             # sắp mở (gần nhất)
        return (1, created)                           # đã đóng (mới nhất)

    candidates = _asgn_candidates(cls, exam_id)
    legacy_owner = _legacy_owner_id(candidates)
    if assignmentId:
        asgn = next((a for a in candidates if str(a.get("id")) == str(assignmentId)), None)
    else:
        asgn = max(candidates, key=_rank) if candidates else None
    if not asgn:
        return JSONResponse({"assigned": False, "isMember": is_member,
                             "className": cls.get("name", "")}, status_code=200)

    # Số lần học sinh đã làm LẦN GIAO BÀI NÀY (mỗi bài nộp = 1 lần) trong lớp này
    attempts_used = 0
    if studentId is not None:
        try:
            attempts_used = sum(
                1 for s in db.get_submissions(exam_id)
                if str(s.get("studentId")) == str(studentId)
                and str(s.get("classId")) == str(cls_id)
                and _sub_belongs_to_asgn(s, asgn.get("id"), legacy_owner)
            )
        except Exception:
            attempts_used = 0

    return {
        "assigned":   True,
        "isMember":   is_member,
        "classId":    cls_id,
        "className":  cls.get("name", ""),
        "assignmentId": asgn.get("id"),
        "title":      asgn.get("title") or "",
        "openTime":   asgn.get("openTime"),
        "closeTime":  asgn.get("closeTime") or asgn.get("dueDate"),
        "duration":   asgn.get("duration"),
        "maxAttempts": asgn.get("maxAttempts"),
        "scoreMode":   asgn.get("scoreMode") or "highest",
        "lockScreen":  bool(asgn.get("lockScreen", False)),
        "shuffleQuestions": bool(asgn.get("shuffleQuestions", False)),
        "attemptsUsed": attempts_used,
    }


@app.delete("/api/classes/{cls_id}/assignments/{asgn_id}")
async def delete_assignment_endpoint(cls_id: str, asgn_id: str, caller: dict = Depends(require_auth)):
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền xóa bài tập của lớp này"}, status_code=403)
    def mutate(cls):
        cls["assignments"] = [a for a in cls.get("assignments", []) if a["id"] != asgn_id]
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    publish(_class_audience(cls), {"type": "class.updated", "classId": cls_id})
    return {"ok": True}


@app.put("/api/classes/{cls_id}/assignments/{asgn_id}/deadline")
async def extend_assignment_deadline_endpoint(cls_id: str, asgn_id: str, request: Request,
                                                caller: dict = Depends(require_auth)):
    """Gia hạn (sửa) hạn nộp của một lượt giao bài/đề ĐÃ TỒN TẠI, tại chỗ — không xóa/tạo lại
    nên không mất submissions đã có. Dùng chung cho bài tập (dueDate) và đề thi (closeTime)."""
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền sửa hạn nộp của lớp này"}, status_code=403)

    body = await request.json()
    raw_close = body.get("closeTime")
    try:
        new_close = datetime.fromisoformat(str(raw_close).replace("Z", "+00:00"))
    except Exception:
        return JSONResponse({"error": "Thời gian không hợp lệ."}, status_code=400)
    if new_close <= datetime.now(_tz.utc):
        return JSONResponse({"error": "Hạn mới phải ở tương lai."}, status_code=422)

    err = {}
    def mutate(cls):
        asgn = _find_assignment(cls, asgn_id)
        if not asgn:
            err["resp"] = ("Không tìm thấy bài tập", 404)
            return False
        if asgn.get("openTime"):
            try:
                open_dt = datetime.fromisoformat(str(asgn["openTime"]).replace("Z", "+00:00"))
                if new_close <= open_dt:
                    err["resp"] = ("Hạn mới phải sau thời gian mở đề.", 422)
                    return False
            except Exception:
                pass
        new_close_iso = new_close.isoformat()
        asgn["closeTime"] = new_close_iso
        asgn["dueDate"] = new_close_iso
        if "duration" in body:
            try:
                duration = int(body.get("duration"))
                if duration < 1: raise ValueError()
                asgn["duration"] = duration
            except (TypeError, ValueError):
                err["resp"] = ("Thời gian làm bài phải là số phút lớn hơn 0.", 422)
                return False
        if "openTime" in body:
            raw_open = body.get("openTime")
            try:
                open_dt = datetime.fromisoformat(str(raw_open).replace("Z", "+00:00"))
                if new_close <= open_dt:
                    err["resp"] = ("Hạn mới phải sau thời gian mở đề.", 422)
                    return False
                asgn["openTime"] = open_dt.isoformat()
            except Exception:
                err["resp"] = ("Thời gian mở đề không hợp lệ.", 422)
                return False
        if "maxAttempts" in body:
            raw_max = body.get("maxAttempts")
            try:
                asgn["maxAttempts"] = int(raw_max) if raw_max not in (None, "") else None
                if asgn["maxAttempts"] is not None and asgn["maxAttempts"] < 1: raise ValueError()
            except (TypeError, ValueError):
                err["resp"] = ("Số lần làm tối đa phải từ 1 trở lên hoặc để trống.", 422)
                return False
        if body.get("scoreMode") in ("highest", "average", "latest"):
            asgn["scoreMode"] = body["scoreMode"]
        # Bài đã quá hạn gần như chắc chắn đã bị quét (xem _scan_overdue_assignments) — reset
        # cờ để bài được quét lại theo hạn mới, không bị bỏ sót vĩnh viễn.
        asgn.pop("reportScanned", None)

    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if "resp" in err:
        msg, status = err["resp"]
        return JSONResponse({"error": msg}, status_code=status)
    asgn = _find_assignment(cls, asgn_id)
    publish(_class_audience(cls),
            {"type": "assignment.updated", "classId": cls_id, "assignmentId": asgn_id})
    return asgn


@app.post("/api/classes/{cls_id}/assignments/{asgn_id}/submit")
async def submit_assignment_endpoint(cls_id: str, asgn_id: str, request: Request,
                                      caller: dict = Depends(require_auth)):
    body = await request.json()
    err = {}

    # Toàn bộ đọc-sửa-ghi chạy trong MỘT transaction có khóa dòng — hai học sinh
    # nộp cùng lúc không còn ghi đè mất bài của nhau.
    # Bài IELTS Writing KHÔNG tự chấm khi nộp — giáo viên bấm "Chấm AI" mới chấm
    # (bài nộp mới/nộp lại chưa có aiGrade cho đến khi giáo viên chấm).
    def mutate(cls):
        asgns = cls.get("assignments", [])
        target = next((a for a in asgns if a["id"] == asgn_id), None)
        if not target:
            err["resp"] = ("Không tìm thấy bài tập", 404)
            return False
        due = target.get("closeTime") or target.get("dueDate")
        try:
            if due and datetime.now(_tz.utc) > datetime.fromisoformat(str(due).replace("Z", "+00:00")):
                err["resp"] = ("Đã quá thời hạn nộp bài.", 403)
                return False
        except Exception:
            pass
        subs = target.get("submissions", [])
        sub = {"studentId": caller["id"], "studentName": caller.get("name", ""),
               "submittedAt": _now_iso(), "files": body.get("files", []), "note": body.get("note", "")}
        idx = next((j for j, s in enumerate(subs) if str(s.get("studentId")) == str(caller["id"])), None)
        if idx is not None: subs[idx] = sub
        else: subs.append(sub)
        target["submissions"] = subs
        cls["assignments"] = asgns

    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if "resp" in err:
        msg, status = err["resp"]
        return JSONResponse({"error": msg}, status_code=status)
    # Giáo viên đang mở bảng bài nộp thấy bài mới hiện ra ngay, không phải F5.
    publish(_class_teacher_ids(cls),
            {"type": "submission.new", "classId": cls_id, "assignmentId": asgn_id})
    return {"ok": True}


@app.get("/api/classes/{cls_id}/assignments/{asgn_id}/submissions")
async def get_assignment_submissions(cls_id: str, asgn_id: str, teacherId: str = None,
                                      caller: dict = Depends(require_auth)):
    cls = db.get_class(cls_id)
    if not cls: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls, caller["id"]):
        return JSONResponse({"error": "Không có quyền xem bài nộp của lớp này"}, status_code=403)
    for a in cls.get("assignments", []):
        if a["id"] == asgn_id:
            return {"submissions": a.get("submissions", []), "members": cls.get("members", [])}
    return JSONResponse({"error": "Không tìm thấy bài tập"}, status_code=404)


@app.delete("/api/classes/{cls_id}/assignments/{asgn_id}/submissions/{student_id}")
async def delete_assignment_submission(cls_id: str, asgn_id: str, student_id: str,
                                        caller: dict = Depends(require_auth)):
    """Giáo viên xóa bài nộp (file) của một học sinh cho bài tập trong lớp."""
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền xóa bài nộp của lớp này"}, status_code=403)
    err = {}

    def mutate(cls):
        target = next((a for a in cls.get("assignments", []) if a["id"] == asgn_id), None)
        if not target:
            err["msg"] = "Không tìm thấy bài tập"
            return False
        target["submissions"] = [
            s for s in target.get("submissions", [])
            if str(s.get("studentId")) != str(student_id)
        ]
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if err:
        return JSONResponse({"error": err["msg"]}, status_code=404)
    return {"ok": True}


# ─── IELTS Writing AI grading ────────────────────────────────────────────────
# (Khôi phục từ commit aaffdbb — bị mất trong commit Big_Update b27b040 khiến
#  nộp bài Writing văng NameError và nút "Chấm AI"/bảng điểm trả 404.)

def _find_assignment(cls: dict, asgn_id: str):
    return next((a for a in cls.get("assignments", []) if a.get("id") == asgn_id), None)


def _student_speaking_label(cls: dict, student_id, subject) -> str:
    """Nhãn phân loại IELTS Speaking của học sinh trong lớp: 'yeu' (mặc định) | 'on'."""
    primary = cls.get("subject") or (cls.get("subjects") or [None])[0]
    target_subj = subject or primary
    for m in cls.get("members", []):
        if str(m.get("userId")) == str(student_id) and (m.get("subject") or primary) == target_subj:
            return m.get("speakingLevel") if m.get("speakingLevel") in ("yeu", "on") else "yeu"
    return "yeu"


def _save_ai_grade(cls_id: str, asgn_id: str, student_id: str, grade: dict) -> None:
    """Ghi kết quả chấm vào submission (khóa dòng để không ghi đè bài nộp song song)."""
    def mutate(cls):
        asgn = _find_assignment(cls, asgn_id)
        if not asgn:
            return False
        for s in asgn.get("submissions", []):
            if str(s.get("studentId")) == str(student_id):
                s["aiGrade"] = grade
                return None
        return False
    db.update_class_atomic(cls_id, mutate)


def _grade_submission_sync(cls_id: str, asgn_id: str, student_id: str) -> dict:
    """Chạy toàn bộ pipeline chấm (blocking) và lưu kết quả."""
    cls = db.get_class(cls_id)
    if not cls:
        return {"status": "error", "error": "Không tìm thấy lớp."}
    asgn = _find_assignment(cls, asgn_id)
    if not asgn:
        return {"status": "error", "error": "Không tìm thấy bài tập."}
    is_speaking = asgn.get("kind") == "speaking"
    if not asgn.get("writingTask") and not asgn.get("listeningTask") and not is_speaking:
        return {"status": "error", "error": "Bài tập này không bật chấm AI."}
    sub = next((s for s in asgn.get("submissions", [])
                if str(s.get("studentId")) == str(student_id)), None)
    if not sub:
        return {"status": "error", "error": "Học sinh chưa nộp bài."}
    try:
        if asgn.get("listeningTask"):
            grade = listening.run_grading(_get_groq(), asgn, sub, CLASS_DOCS_DIR)
        elif is_speaking:
            label = _student_speaking_label(cls, student_id, asgn.get("subject"))
            grade = speaking.run_grading(_get_groq(), asgn, sub, CLASS_DOCS_DIR, label)
        else:
            grade = ielts.run_grading(_get_groq(), asgn, sub, CLASS_DOCS_DIR)
    except Exception as e:
        grade = {"status": "error", "error": f"Lỗi khi chấm: {e}", "gradedAt": _now_iso()}
    _save_ai_grade(cls_id, asgn_id, student_id, grade)
    return grade


@app.post("/api/classes/{cls_id}/assignments/{asgn_id}/grade/{student_id}")
async def grade_submission_endpoint(cls_id: str, asgn_id: str, student_id: str,
                                     caller: dict = Depends(require_auth)):
    """Chấm (hoặc chấm lại) bài IELTS Writing của một học sinh."""
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền chấm bài của lớp này"}, status_code=403)
    _save_ai_grade(cls_id, asgn_id, student_id, {"status": "pending"})
    grade = await asyncio.to_thread(_grade_submission_sync, cls_id, asgn_id, student_id)
    if grade.get("status") == "error":
        return JSONResponse({"error": grade.get("error", "Chấm thất bại"), "aiGrade": grade}, status_code=422)
    # Học sinh đang mở trang lớp thấy điểm hiện ra ngay khi giáo viên chấm xong.
    publish([student_id] + _class_teacher_ids(cls0),
            {"type": "grade.updated", "classId": cls_id, "assignmentId": asgn_id})
    return {"ok": True, "aiGrade": grade}


@app.put("/api/classes/{cls_id}/assignments/{asgn_id}/grade/{student_id}")
async def edit_ai_grade_endpoint(cls_id: str, asgn_id: str, student_id: str, request: Request,
                                  caller: dict = Depends(require_auth)):
    """Giáo viên sửa tay kết quả chấm AI (band, nhận xét, chú thích lỗi trong bài làm)."""
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền sửa điểm của lớp này"}, status_code=403)
    asgn = _find_assignment(cls0, asgn_id)
    if not asgn:
        return JSONResponse({"error": "Không tìm thấy bài tập"}, status_code=404)
    sub = next((s for s in asgn.get("submissions", []) if str(s.get("studentId")) == str(student_id)), None)
    if not sub or (sub.get("aiGrade") or {}).get("status") != "done":
        return JSONResponse({"error": "Bài này chưa có kết quả chấm AI để sửa"}, status_code=422)

    patch = await request.json()
    if asgn.get("listeningTask"):
        updated = listening.apply_manual_edit(sub["aiGrade"], patch, caller["id"])
    elif asgn.get("kind") == "speaking":
        updated = speaking.apply_manual_edit(sub["aiGrade"], patch, caller["id"])
    else:
        updated = ielts.apply_manual_edit(sub["aiGrade"], patch, caller["id"])
    _save_ai_grade(cls_id, asgn_id, student_id, updated)
    publish([student_id] + _class_teacher_ids(cls0),
            {"type": "grade.updated", "classId": cls_id, "assignmentId": asgn_id})
    return {"ok": True, "aiGrade": updated}


@app.get("/api/classes/{cls_id}/assignments/{asgn_id}/grades-summary")
async def grades_summary_endpoint(cls_id: str, asgn_id: str):
    """Bảng tóm tắt thống kê điểm AI từng học sinh (học sinh & giáo viên đều xem được)."""
    cls = db.get_class(cls_id)
    if not cls:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    asgn = _find_assignment(cls, asgn_id)
    if not asgn:
        return JSONResponse({"error": "Không tìm thấy bài tập"}, status_code=404)

    if asgn.get("kind") == "speaking":
        rows, bands = [], []
        for s in asgn.get("submissions", []):
            g = s.get("aiGrade") or {}
            t1 = g.get("task1") or {}
            t2 = g.get("task2")
            rows.append({
                "studentId": s.get("studentId"), "studentName": s.get("studentName", ""),
                "submittedAt": s.get("submittedAt"), "status": g.get("status") or "none",
                "studentLabel": g.get("studentLabel"),
                "task1Band": t1.get("overallBand"),
                "task2Band": (t2 or {}).get("overallBand") if t2 else None,
                "overallBand": g.get("overallBand"),
            })
            if g.get("status") == "done" and g.get("overallBand") is not None:
                bands.append(g["overallBand"])
        rows.sort(key=lambda r: (-(r["overallBand"] or -1), r["studentName"]))
        stats = {
            "graded": len(bands), "total": len(rows),
            "avg": round(sum(bands) / len(bands), 2) if bands else None,
            "max": max(bands) if bands else None,
            "min": min(bands) if bands else None,
        }
        return {"kind": "speaking", "rows": rows, "stats": stats}

    is_listening = bool(asgn.get("listeningTask"))
    criteria_keys = listening.CRITERIA_KEYS if is_listening else ielts.CRITERIA_KEYS
    rows, bands = [], []
    for s in asgn.get("submissions", []):
        g = s.get("aiGrade") or {}
        crit = g.get("criteria") or {}
        row = {
            "studentId": s.get("studentId"), "studentName": s.get("studentName", ""),
            "submittedAt": s.get("submittedAt"), "status": g.get("status") or "none",
            "wordCount": g.get("wordCount"), "overallBand": g.get("overallBand"),
        }
        for k in criteria_keys:
            row[k] = (crit.get(k) or {}).get("band")
        rows.append(row)
        if g.get("status") == "done" and g.get("overallBand") is not None:
            bands.append(g["overallBand"])
    rows.sort(key=lambda r: (-(r["overallBand"] or -1), r["studentName"]))
    stats = {
        "graded": len(bands), "total": len(rows),
        "avg": round(sum(bands) / len(bands), 2) if bands else None,
        "max": max(bands) if bands else None,
        "min": min(bands) if bands else None,
    }
    return {"writingTask": asgn.get("writingTask"), "listeningTask": is_listening,
            "criterionLabel":
            ("Task Achievement" if asgn.get("writingTask") == "task1" else "Task Response"),
            "rows": rows, "stats": stats}


# ─── End IELTS Writing AI grading ────────────────────────────────────────────


@app.post("/api/classes/{cls_id}/documents")
async def add_class_doc_endpoint(cls_id: str, request: Request, caller: dict = Depends(require_auth)):
    body = await request.json()
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền thêm tài liệu vào lớp này"}, status_code=403)

    def mutate(cls):
        cls.setdefault("documents", []).append(body)
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    publish(_class_audience(cls), {"type": "class.updated", "classId": cls_id})
    return {"ok": True}


@app.delete("/api/classes/{cls_id}/documents/{doc_id}")
async def remove_class_doc_endpoint(cls_id: str, doc_id: str, caller: dict = Depends(require_auth)):
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền xóa tài liệu của lớp này"}, status_code=403)
    def mutate(cls):
        cls["documents"] = [d for d in cls.get("documents", []) if d.get("id") != doc_id]
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    publish(_class_audience(cls), {"type": "class.updated", "classId": cls_id})
    return {"ok": True}


@app.patch("/api/classes/{cls_id}/documents/{doc_id}")
async def update_class_doc_endpoint(cls_id: str, doc_id: str, request: Request,
                                     caller: dict = Depends(require_auth)):
    """Cập nhật một vài field của 1 document đã có (vd: order khi kéo-thả sắp xếp lại
    các bước đáp án giải) — không phải thay thế toàn bộ document."""
    body = await request.json()
    cls0 = db.get_class(cls_id)
    if cls0 is None:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls0, caller["id"]):
        return JSONResponse({"error": "Không có quyền sửa tài liệu của lớp này"}, status_code=403)

    def mutate(cls):
        for d in cls.get("documents", []):
            if d.get("id") == doc_id:
                d.update(body)
                return
    cls = db.update_class_atomic(cls_id, mutate)
    if cls is None: return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    return {"ok": True}


@app.get("/api/notifications")
async def get_notifications_endpoint(caller: dict = Depends(require_auth)):
    return db.get_notifs_for_user(str(caller["id"]))


@app.post("/api/notifications/read")
async def mark_notification_read(request: Request, caller: dict = Depends(require_auth)):
    body = await request.json()
    db.mark_notif_read(body.get("id", ""))
    return {"ok": True}


@app.post("/api/notifications/read-all")
async def mark_all_read(caller: dict = Depends(require_auth)):
    db.mark_all_notifs_read(str(caller["id"]))
    return {"ok": True}


# ─── Ôn luyện IELTS (từ vựng) — thử nghiệm riêng tư 1 tài khoản ───────────────

@app.get("/api/vocab-progress")
async def get_vocab_progress_endpoint(caller: dict = Depends(require_vocab_beta_user)):
    return db.get_vocab_progress(caller["id"])


@app.post("/api/vocab-progress/queue")
async def set_vocab_queue_endpoint(request: Request, caller: dict = Depends(require_vocab_beta_user)):
    body = await request.json()
    word_id = int(body.get("wordId"))
    in_queue = bool(body.get("inQueue"))
    if word_id < 1 or not db.user_owns_vocab(caller["id"], word_id):
        raise HTTPException(404, "Không tìm thấy từ")
    return db.upsert_vocab_queue(caller["id"], word_id, in_queue)


@app.post("/api/vocab-progress/result")
async def record_vocab_result_endpoint(request: Request, caller: dict = Depends(require_vocab_beta_user)):
    body = await request.json()
    word_id = int(body.get("wordId"))
    correct = bool(body.get("correct"))
    if word_id < 1 or not db.user_owns_vocab(caller["id"], word_id):
        raise HTTPException(404, "Không tìm thấy từ")
    return db.record_vocab_result(caller["id"], word_id, correct)


@app.post("/api/vocab-progress/review")
async def review_vocab_endpoint(request: Request, caller: dict = Depends(require_vocab_beta_user)):
    """Một lần ôn trong lịch chống quên: grade 1 Quên · 2 Khó · 3 Nhớ · 4 Dễ."""
    body = await request.json()
    try:
        word_id, grade = int(body.get("wordId")), int(body.get("grade"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Thiếu wordId/grade")
    if word_id < 1 or grade not in (1, 2, 3, 4) or not db.user_owns_vocab(caller["id"], word_id):
        raise HTTPException(404, "Không tìm thấy từ")
    return db.review_vocab(caller["id"], word_id, grade, str(body.get("mode") or "")[:20])


@app.get("/api/vocab/today")
async def vocab_today_endpoint(caller: dict = Depends(require_vocab_beta_user)):
    return db.vocab_today(caller["id"])


@app.post("/api/vocab/context")
async def vocab_context_create(request: Request, caller: dict = Depends(require_vocab_beta_user)):
    """AI viết đoạn văn mới lồng các từ đang ôn (mỗi lần một thể loại khác)."""
    body = await request.json()
    words = []
    for w in (body.get("words") or [])[:8]:
        try:
            wid = int(w.get("id"))
        except (TypeError, ValueError, AttributeError):
            continue
        if wid >= 1 and str(w.get("word") or "").strip() and db.user_owns_vocab(caller["id"], wid):
            words.append({"id": wid, "word": str(w["word"]).strip()[:80], "pos": str(w.get("pos") or "")[:12],
                          "vietnamese": str(w.get("vietnamese") or "")[:160]})
    if len(words) < 2:
        raise HTTPException(400, "Cần ít nhất 2 từ để viết đoạn văn.")
    recent = db.vocab_context_genres(caller["id"], [w["id"] for w in words])
    try:
        data = await run_in_threadpool(vocab_context.generate, _writing_llm(), words, recent)
    except ValueError as e:
        raise HTTPException(502, str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không tạo được đoạn văn: {e}")
    return db.add_vocab_context(caller["id"], data["wordIds"], data)


@app.get("/api/vocab/contexts")
async def vocab_context_list(wordId: Optional[int] = None, caller: dict = Depends(require_vocab_beta_user)):
    return db.list_vocab_contexts(caller["id"], wordId)


@app.get("/api/vocab/contexts/{cid}")
async def vocab_context_get(cid: int, caller: dict = Depends(require_vocab_beta_user)):
    c = db.get_vocab_context(caller["id"], cid)
    if not c:
        raise HTTPException(404, "Không tìm thấy đoạn văn")
    return c


@app.post("/api/vocab-progress/clear-queue")
async def clear_vocab_queue_endpoint(caller: dict = Depends(require_vocab_beta_user)):
    db.clear_vocab_queue(caller["id"])
    return {"ok": True}


def _groq_chat_with_key_rotation(*, model: str, messages: list, temperature: float, max_tokens: int, **extra):
    """Xoay vòng key dự phòng khi bị rate-limit (429) — theo đúng convention của
    generate_questions_api, giữ hành vi này khi chạm tới load_api_keys."""
    keys = load_api_keys()
    last_err = None
    for key in keys:
        try:
            return Groq(api_key=key).chat.completions.create(
                model=model, messages=messages, temperature=temperature, max_tokens=max_tokens, **extra,
            )
        except Exception as e:
            last_err = e
            err_str = str(e)
            if "429" in err_str or "rate_limit" in err_str.lower():
                continue
            raise
    raise last_err


@app.post("/api/vocab/examples")
async def vocab_generate_examples(request: Request, caller: dict = Depends(require_vocab_beta_user)):
    body = await request.json()
    word = (body.get("word") or "").strip()
    vietnamese = (body.get("vietnamese") or "").strip()
    if not word:
        raise HTTPException(400, "word là bắt buộc")
    try:
        resp = _groq_chat_with_key_rotation(
            model=vocab_ai.TEXT_MODEL,
            messages=[
                {"role": "system", "content": "You are an English teacher. Return ONLY valid JSON, no markdown, no explanation."},
                {"role": "user", "content": vocab_ai.EXAMPLES_PROMPT.format(word=word, vietnamese=vietnamese)},
            ],
            temperature=0.7,
            max_tokens=400,
        )
        return vocab_ai.parse_llm_json(resp.choices[0].message.content)
    except ValueError as e:
        raise HTTPException(502, str(e))


@app.post("/api/vocab/check-sentence")
async def vocab_check_sentence(request: Request, caller: dict = Depends(require_vocab_beta_user)):
    """Bài luyện "Đặt câu với từ": AI (Qwen trên GPU, lỗi thì Groq) chấm câu học sinh tự đặt.
    Dùng đúng từ và đạt từ 7/10 trở lên thì cộng 1 lần đúng vào tiến độ của từ đó."""
    body = await request.json()
    sentence = str(body.get("sentence") or "").strip()
    word = str(body.get("word") or "").strip()
    if not word or not sentence:
        raise HTTPException(400, "Thiếu từ hoặc câu.")
    if len(sentence) > 600:
        raise HTTPException(400, "Câu quá dài — chỉ cần 1 câu.")
    try:
        result = await run_in_threadpool(
            vocab_ai.check_sentence, _writing_llm(), word[:80],
            str(body.get("pos") or "")[:20], str(body.get("vietnamese") or "")[:200], sentence,
            str(body.get("skill") or "")[:10])
    except Exception as e:
        raise HTTPException(502, f"Không chấm được câu: {e}")
    try:
        word_id = int(body.get("wordId"))
    except (TypeError, ValueError):
        word_id = None
    if word_id and word_id >= 1 and db.user_owns_vocab(caller["id"], word_id):
        passed = result["usedCorrectly"] and result["score"] >= 7
        result["progress"] = db.record_vocab_result(caller["id"], word_id, passed)
    return result


# ─── Kho từ riêng: bôi đen từ khi đọc/viết → tra nghĩa → lưu ──────────────────

@app.get("/api/vocab/mine")
async def vocab_mine_list(caller: dict = Depends(require_ielts_beta_user)):
    return db.list_user_vocab(caller["id"])


@app.post("/api/vocab/lookup")
async def vocab_lookup(request: Request, caller: dict = Depends(require_ielts_beta_user)):
    """Tra nghĩa theo ngữ cảnh (chưa lưu). Từ đã có trong kho thì trả luôn bản đã lưu."""
    body = await request.json()
    text = " ".join(str(body.get("text") or "").split())[:80]
    if not text or len(text.split()) > 6:
        raise HTTPException(400, "Chỉ bôi đen 1 từ hoặc cụm ngắn (tối đa 6 từ).")
    context = " ".join(str(body.get("context") or "").split())[:500]
    try:
        entry = await run_in_threadpool(vocab_ai.lookup_word, _writing_llm(), text, context)
    except Exception as e:
        raise HTTPException(502, f"Không tra được nghĩa: {e}")
    saved = db.find_user_vocab(caller["id"], entry["word"])
    return {"entry": entry, "saved": saved}


@app.post("/api/vocab/mine")
async def vocab_mine_add(request: Request, caller: dict = Depends(require_ielts_beta_user)):
    body = await request.json()
    e = body.get("entry") if isinstance(body.get("entry"), dict) else {}
    word = " ".join(str(e.get("word") or "").split())[:60]
    if not word or not e.get("vietnamese"):
        raise HTTPException(400, "Thiếu từ hoặc nghĩa.")
    keep = ("pos", "vietnamese", "ipa", "example", "collocations", "family", "level", "note")
    data = {k: e[k] for k in keep if k in e}
    data["category"] = "mine"
    source = str(body.get("source") or "")[:20]
    return db.add_user_vocab(caller["id"], word, data, source)


@app.delete("/api/vocab/mine/{word_id}")
async def vocab_mine_delete(word_id: int, caller: dict = Depends(require_ielts_beta_user)):
    if not db.delete_user_vocab(caller["id"], word_id):
        raise HTTPException(404, "Không tìm thấy từ.")
    return {"ok": True}


# ─── Luyện Reading IELTS ────────────────────────────────────────────────────

def _reading_or_404(caller: dict, pid: int) -> dict:
    p = db.get_reading_passage(caller["id"], pid)
    if not p:
        raise HTTPException(404, "Không tìm thấy bài đọc.")
    return p


def _reading_view(p: dict) -> dict:
    """Chưa nộp lần nào → giấu đáp án/trích dẫn/giải thích."""
    return p if p["attempts"] else {**p, "data": reading_practice.public_view(p["data"])}


@app.get("/api/reading/passages")
async def reading_list(caller: dict = Depends(require_ielts_beta_user)):
    return db.list_reading_passages(caller["id"])


def _reading_job(job_id: str, user_id, mode: str, topic: str, types: list, level: str):
    job = READING_JOBS[job_id]

    def progress(pct: int, msg: str):
        job["progress"], job["message"] = pct, msg

    try:
        if mode == "test":
            data = reading_practice.generate_test(_writing_llm, topic, progress)
        else:
            progress(10, "AI đang viết bài đọc và câu hỏi…")
            data = reading_practice.generate(_writing_llm(), topic, types or None, level)
        job["passageId"] = db.create_reading_passage(user_id, data)["id"]
        job["status"], job["progress"], job["message"] = "done", 100, "Xong"
    except Exception as e:
        traceback.print_exc()
        job["status"], job["error"] = "error", f"Không tạo được bài đọc: {e or e.__class__.__name__}"


@app.post("/api/reading/passages")
async def reading_create(request: Request, caller: dict = Depends(require_ielts_beta_user)):
    body = await request.json()
    mode = "test" if body.get("mode") == "test" else "passage"
    types = [t for t in (body.get("types") or []) if t in reading_practice.QUESTION_TYPES][:5]
    uid = str(caller["id"])
    running = next((k for k, v in READING_JOBS.items() if v["userId"] == uid and v["status"] == "running"), None)
    if running:            # mỗi người 1 bài đang tạo — trả lại job cũ để tab mới theo dõi tiếp
        return {"jobId": running}
    job_id = uuid.uuid4().hex
    READING_JOBS[job_id] = {"userId": uid, "status": "running", "progress": 0, "message": "Đang bắt đầu…",
                            "passageId": None, "error": None, "created": time.time()}
    threading.Thread(target=_reading_job, daemon=True,
                     args=(job_id, caller["id"], mode, str(body.get("topicHint") or "")[:120], types,
                           str(body.get("level") or reading_practice.DEFAULT_LEVEL))).start()
    return {"jobId": job_id}


@app.get("/api/reading/jobs/{job_id}")
async def reading_job_status(job_id: str, caller: dict = Depends(require_ielts_beta_user)):
    job = READING_JOBS.get(job_id)
    if not job or job["userId"] != str(caller["id"]):
        raise HTTPException(404, "Không tìm thấy tiến trình tạo bài (server có thể vừa khởi động lại).")
    return {k: job[k] for k in ("status", "progress", "message", "passageId", "error")}


@app.get("/api/reading/passages/{pid}")
async def reading_get(pid: int, caller: dict = Depends(require_ielts_beta_user)):
    return _reading_view(_reading_or_404(caller, pid))


@app.delete("/api/reading/passages/{pid}")
async def reading_delete(pid: int, caller: dict = Depends(require_ielts_beta_user)):
    if not db.delete_reading_passage(caller["id"], pid):
        raise HTTPException(404, "Không tìm thấy bài đọc.")
    return {"ok": True}


@app.post("/api/reading/passages/{pid}/submit")
async def reading_submit(pid: int, request: Request, caller: dict = Depends(require_ielts_beta_user)):
    body = await request.json()
    answers = body.get("answers") if isinstance(body.get("answers"), dict) else {}
    answers = {str(k)[:4]: str(v)[:60] for k, v in list(answers.items())[:60]}
    try:
        seconds = max(0, min(6 * 3600, int(body.get("seconds") or 0)))
    except (TypeError, ValueError):
        seconds = None
    p = _reading_or_404(caller, pid)
    result = reading_practice.grade(p["data"], answers)
    db.add_reading_attempt(caller["id"], pid, answers, result, seconds)
    return _reading_or_404(caller, pid)       # đã có lần nộp → trả bản đầy đủ đáp án


# ─── Luyện Listening IELTS ──────────────────────────────────────────────────

LISTENING_MODES = {"full", "1", "2", "3", "4"}


def _listening_or_404(caller: dict, tid: int) -> dict:
    t = db.get_listening_test(caller["id"], tid)
    if not t:
        raise HTTPException(404, "Không tìm thấy đề nghe.")
    return t


def _listening_view(t: dict) -> dict:
    """Chưa nộp lần nào → giấu đáp án, giải thích và lời thoại."""
    return t if t["attempts"] else {**t, "data": listening_practice.public_view(t["data"])}


def _listening_job(job_id: str, user_id, mode: str, topic: str, level: str = listening_practice.DEFAULT_LEVEL):
    job = LISTENING_JOBS[job_id]

    def progress(pct: int, msg: str):
        job["progress"], job["message"] = pct, msg

    try:
        data = listening_practice.generate(_writing_llm, mode, topic, progress, level)
        job["testId"] = db.create_listening_test(user_id, data)["id"]
        job["status"], job["progress"], job["message"] = "done", 100, "Xong"
    except Exception as e:
        traceback.print_exc()
        job["status"], job["error"] = "error", str(e) or e.__class__.__name__


@app.get("/api/listening/tests")
async def listening_list(caller: dict = Depends(require_ielts_beta_user)):
    return db.list_listening_tests(caller["id"])


@app.post("/api/listening/tests")
async def listening_create(request: Request, caller: dict = Depends(require_ielts_beta_user)):
    body = await request.json()
    mode = str(body.get("mode") or "full")
    if mode not in LISTENING_MODES:
        raise HTTPException(400, "Chế độ không hợp lệ.")
    uid = str(caller["id"])
    running = next((k for k, v in LISTENING_JOBS.items() if v["userId"] == uid and v["status"] == "running"), None)
    if running:            # mỗi người 1 đề đang tạo — trả lại job cũ để tab mới theo dõi tiếp
        return {"jobId": running}
    job_id = uuid.uuid4().hex
    LISTENING_JOBS[job_id] = {"userId": uid, "status": "running", "progress": 0, "message": "Đang bắt đầu…",
                              "testId": None, "error": None, "created": time.time()}
    threading.Thread(target=_listening_job, daemon=True,
                     args=(job_id, caller["id"], mode, str(body.get("topicHint") or "")[:120],
                           str(body.get("level") or listening_practice.DEFAULT_LEVEL))).start()
    return {"jobId": job_id}


@app.get("/api/listening/jobs/{job_id}")
async def listening_job_status(job_id: str, caller: dict = Depends(require_ielts_beta_user)):
    job = LISTENING_JOBS.get(job_id)
    if not job or job["userId"] != str(caller["id"]):
        raise HTTPException(404, "Không tìm thấy tiến trình tạo đề (server có thể vừa khởi động lại).")
    return {k: job[k] for k in ("status", "progress", "message", "testId", "error")}


@app.get("/api/listening/tests/{tid}")
async def listening_get(tid: int, caller: dict = Depends(require_ielts_beta_user)):
    return _listening_view(_listening_or_404(caller, tid))


@app.get("/api/listening/tests/{tid}/audio/{part}")
async def listening_audio(tid: int, part: int, caller: dict = Depends(require_ielts_beta_user)):
    """Audio đi qua API (cần đăng nhập) thay vì thư mục tĩnh — client tải bằng fetch có token."""
    t = _listening_or_404(caller, tid)
    p = next((x for x in t["data"].get("parts") or [] if x.get("part") == part), None)
    path = listening_practice.AUDIO_DIR / str((p or {}).get("audio") or "")
    if not p or not path.is_file():
        raise HTTPException(404, "Không tìm thấy file nghe.")
    return FileResponse(str(path), media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.delete("/api/listening/tests/{tid}")
async def listening_delete(tid: int, caller: dict = Depends(require_ielts_beta_user)):
    data = db.delete_listening_test(caller["id"], tid)
    if data is None:
        raise HTTPException(404, "Không tìm thấy đề nghe.")
    for f in listening_practice.audio_files(data):
        f.unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/listening/tests/{tid}/submit")
async def listening_submit(tid: int, request: Request, caller: dict = Depends(require_ielts_beta_user)):
    body = await request.json()
    answers = body.get("answers") if isinstance(body.get("answers"), dict) else {}
    answers = {str(k)[:4]: str(v)[:60] for k, v in answers.items()}
    t = _listening_or_404(caller, tid)
    db.add_listening_attempt(caller["id"], tid, answers, listening_practice.grade(t["data"], answers))
    return _listening_or_404(caller, tid)      # đã nộp → trả bản đầy đủ đáp án + lời thoại


# ─── Bé luyện chép chính tả (trang Listening) ────────────────────────────────

def _dictation_or_404(caller: dict, set_id: int) -> dict:
    s = db.get_dictation_set(caller["id"], set_id)
    if not s:
        raise HTTPException(404, "Không tìm thấy bộ chép chính tả.")
    return s


def _dictation_view(s: dict) -> dict:
    done = {a["itemId"] for a in s["attempts"]}
    return {**s, "data": dictation_practice.public_view(s["data"], done)}


@app.get("/api/listening/dictation")
async def dictation_list(caller: dict = Depends(require_ielts_beta_user)):
    return db.list_dictation_sets(caller["id"])


@app.post("/api/listening/dictation")
async def dictation_create(request: Request, caller: dict = Depends(require_ielts_beta_user)):
    body = await request.json()
    level = str(body.get("level") or dictation_practice.DEFAULT_LEVEL)
    try:
        data = await run_in_threadpool(dictation_practice.generate, _writing_llm(), level,
                                       str(body.get("topicHint") or "")[:120])
    except ValueError as e:
        raise HTTPException(502, str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không tạo được bộ câu: {e}")
    return _dictation_view(_dictation_or_404(caller, db.create_dictation_set(caller["id"], data)["id"]))


@app.get("/api/listening/dictation/{set_id}")
async def dictation_get(set_id: int, caller: dict = Depends(require_ielts_beta_user)):
    return _dictation_view(_dictation_or_404(caller, set_id))


@app.get("/api/listening/dictation/{set_id}/audio/{item_id}")
async def dictation_audio(set_id: int, item_id: int, caller: dict = Depends(require_ielts_beta_user)):
    s = _dictation_or_404(caller, set_id)
    it = next((x for x in s["data"].get("items") or [] if x.get("id") == item_id), None)
    path = dictation_practice.audio_path(it or {})
    if not it or not path.is_file():
        raise HTTPException(404, "Không tìm thấy file nghe.")
    return FileResponse(str(path), media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/listening/dictation/{set_id}/check")
async def dictation_check(set_id: int, request: Request, caller: dict = Depends(require_ielts_beta_user)):
    """Chấm bằng code. Câu đã nộp rồi thì lần sau vẫn chấm (để luyện lại) nhưng giữ lần đầu làm điểm."""
    body = await request.json()
    text = str(body.get("text") or "").strip()[:600]
    try:
        item_id = int(body.get("itemId"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Câu không hợp lệ.")
    s = _dictation_or_404(caller, set_id)
    it = next((x for x in s["data"].get("items") or [] if x.get("id") == item_id), None)
    if not it:
        raise HTTPException(400, "Câu không hợp lệ.")
    try:
        plays = max(0, min(20, int(body.get("plays") or 0)))
    except (TypeError, ValueError):
        plays = 0
    result = dictation_practice.check(it["text"], text)
    result["plays"] = plays
    db.add_dictation_attempt(caller["id"], set_id, item_id, text, result)
    return _dictation_view(_dictation_or_404(caller, set_id))


@app.delete("/api/listening/dictation/{set_id}")
async def dictation_delete(set_id: int, caller: dict = Depends(require_ielts_beta_user)):
    data = db.delete_dictation_set(caller["id"], set_id)
    if data is None:
        raise HTTPException(404, "Không tìm thấy bộ chép chính tả.")
    for f in dictation_practice.audio_files(data):
        f.unlink(missing_ok=True)
    return {"ok": True}


# ─── Luyện Speaking IELTS ─────────────────────────────────────────────────────
# Ghi âm → Groq Whisper (timestamp từng từ) → chỉ số do code tính → LLM chấm ngôn ngữ.
# Đều chạy trong threadpool: một lần chấm mất 10-20 s.

def _speaking_or_404(caller: dict, set_id: int) -> dict:
    s = db.get_speaking_set(caller["id"], set_id)
    if not s:
        raise HTTPException(404, "Không tìm thấy đề Speaking.")
    return {**s, "data": speaking_practice.public_view(s["data"])}


@app.get("/api/speaking/sets")
async def speaking_list(caller: dict = Depends(require_ielts_beta_user)):
    return db.list_speaking_sets(caller["id"])


@app.post("/api/speaking/sets")
async def speaking_create(request: Request, caller: dict = Depends(require_ielts_beta_user)):
    body = await request.json()
    mode = "drill" if body.get("mode") == "drill" else "test"
    try:
        part = int(body.get("part") or 1)
    except (TypeError, ValueError):
        part = 1
    try:
        data = await run_in_threadpool(speaking_practice.generate, _writing_llm(), mode, part,
                                       str(body.get("topicHint") or "")[:120], db.recent_speaking_themes(caller["id"]))
    except ValueError as e:
        raise HTTPException(502, str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không tạo được đề Speaking: {e}")
    return _speaking_or_404(caller, db.create_speaking_set(caller["id"], data))


@app.post("/api/speaking/reflex")
async def speaking_reflex_create(request: Request, caller: dict = Depends(require_ielts_beta_user)):
    """Luyện phản xạ / tốc độ nói: quick | minute | translate | pace (xem speaking_reflex.py)."""
    body = await request.json()
    mode = str(body.get("mode") or "")
    if mode not in speaking_reflex.MODES:
        raise HTTPException(400, "Chế độ không hợp lệ.")
    try:
        wpm = int(body.get("targetWpm") or 140)
    except (TypeError, ValueError):
        wpm = 140
    try:
        data = await run_in_threadpool(speaking_reflex.generate, _writing_llm(), mode, str(body.get("level") or "medium"),
                                       str(body.get("topicHint") or "")[:120], wpm)
    except ValueError as e:
        raise HTTPException(502, str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không tạo được bài luyện: {e}")
    return _speaking_or_404(caller, db.create_speaking_set(caller["id"], data))


# ─── Luyện phát âm (pronunciation_practice.py + pron_engine.py) ─────────────
# Dùng chung bảng và route của Speaking (xem bộ, audio câu mẫu, nộp bài, nghe lại). Model âm vị nạp lười ở
# lần chấm đầu (~400 MB RAM), chạy 1 lần 1 request (khoá trong pron_engine).
PRON_MAX_WAV = 2 * 1024 * 1024           # WAV 16 kHz mono 16-bit: ~65 giây


@app.get("/api/pron/info")
async def pron_info(caller: dict = Depends(require_ielts_beta_user)):
    return {"available": pron_engine.available(), "contrasts": pronunciation_practice.contrasts()}


@app.post("/api/pron/sets")
async def pron_create(request: Request, caller: dict = Depends(require_ielts_beta_user)):
    body = await request.json()
    mode = str(body.get("mode") or "")
    if mode not in pronunciation_practice.MODES:
        raise HTTPException(400, "Dạng bài không hợp lệ.")
    llm = _writing_llm() if mode in ("ending", "stress", "shadow") else None
    try:
        data = await run_in_threadpool(pronunciation_practice.generate, llm, mode, str(body.get("contrast") or ""),
                                       str(body.get("topicHint") or "")[:120])
    except ValueError as e:
        raise HTTPException(502, str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không tạo được bài luyện: {e}")
    return _speaking_or_404(caller, db.create_speaking_set(caller["id"], data))


@app.post("/api/pron/sets/{set_id}/quiz")
async def pron_quiz(set_id: int, request: Request, caller: dict = Depends(require_ielts_beta_user)):
    """Lưu kết quả bài nghe chọn / trắc nghiệm (client tự chấm)."""
    s = db.get_speaking_set(caller["id"], set_id)
    if not s or s["data"].get("mode") not in pronunciation_practice.MODES:
        raise HTTPException(404, "Không tìm thấy bài luyện.")
    body = await request.json()
    try:
        correct, total = int(body.get("correct")), int(body.get("total"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Kết quả không hợp lệ.")
    picks = [str(x)[:10] for x in (body.get("picks") or [])][:50]
    result = dict(s.get("result") or {})
    result["quiz"] = {"correct": max(0, correct), "total": max(1, total), "picks": picks}
    db.set_speaking_result(caller["id"], set_id, result)
    return _speaking_or_404(caller, set_id)


@app.get("/api/pron/stats")
async def pron_stats(caller: dict = Depends(require_ielts_beta_user)):
    rows = db.pron_recent_metrics(caller["id"], days=30)
    return {"top": pronunciation_practice.error_stats(rows), "attempts": len(rows)}


@app.get("/api/speaking/sets/{set_id}")
async def speaking_get(set_id: int, caller: dict = Depends(require_ielts_beta_user)):
    return _speaking_or_404(caller, set_id)


@app.delete("/api/speaking/sets/{set_id}")
async def speaking_delete(set_id: int, caller: dict = Depends(require_ielts_beta_user)):
    data = db.delete_speaking_set(caller["id"], set_id)
    if data is None:
        raise HTTPException(404, "Không tìm thấy đề Speaking.")
    speaking_practice.remove_files(data)
    return {"ok": True}


@app.get("/api/speaking/sets/{set_id}/audio/{q_id}")
async def speaking_question_audio(set_id: int, q_id: int, caller: dict = Depends(require_ielts_beta_user)):
    s = db.get_speaking_set(caller["id"], set_id)
    path = speaking_practice.question_audio(s["data"], q_id) if s else None
    if not path or not path.is_file():
        raise HTTPException(404, "Không tìm thấy file nghe.")
    return FileResponse(str(path), media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/speaking/sets/{set_id}/answer")
async def speaking_answer(set_id: int, qId: int = Form(...), audio: UploadFile = File(...),
                          silences: str = Form(""), pcm: Optional[UploadFile] = File(None),
                          caller: dict = Depends(require_ielts_beta_user)):
    s = db.get_speaking_set(caller["id"], set_id)
    if not s:
        raise HTTPException(404, "Không tìm thấy đề Speaking.")
    q = next((x for x in s["data"].get("questions") or [] if x.get("id") == qId), None)
    if not q:
        raise HTTPException(400, "Câu hỏi không hợp lệ.")
    raw = await audio.read(speaking_practice.MAX_UPLOAD + 1)
    if len(raw) > speaking_practice.MAX_UPLOAD:
        raise HTTPException(413, "File ghi âm quá lớn (tối đa 10 MB).")
    if len(raw) < 2000:
        raise HTTPException(422, "Bản ghi âm trống — kiểm tra lại micro.")
    ext = ".ogg" if "ogg" in (audio.content_type or "") else (".mp4" if "mp4" in (audio.content_type or "") else ".webm")
    if q["kind"] in pronunciation_practice.KIND_MODE:   # luyện phát âm: chấm âm vị từ WAV 16 kHz trình duyệt gửi kèm
        if pcm is None:
            raise HTTPException(400, "Thiếu bản ghi PCM — hãy tải lại trang.")
        wav = await pcm.read(PRON_MAX_WAV + 1)
        if len(wav) > PRON_MAX_WAV:
            raise HTTPException(413, "Bản ghi quá dài.")
        try:
            x = pron_engine.read_wav(wav)
            m, result = await run_in_threadpool(pronunciation_practice.evaluate, s["data"], q, x)
        except (ValueError, wave.Error) as e:
            raise HTTPException(422, str(e))
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(502, f"Không chấm được phát âm: {e}")
        name = f"a{uuid.uuid4().hex}{ext}"
        path = speaking_practice.answer_audio(s["data"], name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return db.add_speaking_answer(caller["id"], set_id, qId, m.get("heard", ""), m, result, name)
    try:
        stt = await run_in_threadpool(speaking_practice.transcribe, raw, "answer" + ext)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, str(e))
    try:
        sil = speaking_practice.clean_silences(json.loads(silences) if silences else [], float(stt.get("duration") or 0))
    except (ValueError, TypeError):
        sil = []
    transcript = " ".join(str(stt.get("text") or "").split())
    if q["kind"] in speaking_reflex.MODES:          # luyện phản xạ / tốc độ: chấm theo kiểu riêng
        try:
            m, result = await run_in_threadpool(speaking_reflex.evaluate, _writing_llm(), s["data"], q, stt, sil)
        except ValueError as e:
            raise HTTPException(422, str(e))
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(502, f"Không chấm được: {e}")
        name = f"a{uuid.uuid4().hex}{ext}"
        path = speaking_practice.answer_audio(s["data"], name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return db.add_speaking_answer(caller["id"], set_id, qId, transcript, m, result, name)
    m = speaking_practice.speech_metrics(stt, q["kind"], sil)
    if m.get("empty") or m["words"] < 3:
        raise HTTPException(422, "Không nghe rõ câu trả lời (quá ngắn hoặc chỉ có tiếng ồn). Hãy nói lại gần micro hơn.")
    cue = next((x.get("cue") for x in s["data"]["questions"] if x.get("cue")), None) if q["kind"] in ("p2", "p2f") else None
    try:
        result = await run_in_threadpool(speaking_practice.grade_answer, _writing_llm(), q, transcript, m, cue)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không chấm được câu trả lời: {e}")
    name = f"a{uuid.uuid4().hex}{ext}"
    path = speaking_practice.answer_audio(s["data"], name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return db.add_speaking_answer(caller["id"], set_id, qId, transcript, m, result, name)


@app.get("/api/speaking/sets/{set_id}/answers/{answer_id}/audio")
async def speaking_answer_audio(set_id: int, answer_id: int, caller: dict = Depends(require_ielts_beta_user)):
    s = db.get_speaking_set(caller["id"], set_id)
    a = db.get_speaking_answer(caller["id"], set_id, answer_id)
    path = speaking_practice.answer_audio(s["data"], a["audio"]) if s and a and a.get("audio") else None
    if not path or not path.is_file():
        raise HTTPException(404, "Không tìm thấy bản ghi âm.")
    mt = {".ogg": "audio/ogg", ".mp4": "audio/mp4"}.get(path.suffix, "audio/webm")
    return FileResponse(str(path), media_type=mt, headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/speaking/sets/{set_id}/answers/{answer_id}/model-audio")
async def speaking_model_audio(set_id: int, answer_id: int, caller: dict = Depends(require_ielts_beta_user)):
    s = db.get_speaking_set(caller["id"], set_id)
    a = db.get_speaking_answer(caller["id"], set_id, answer_id)
    text = ((a or {}).get("result") or {}).get("model") if s else ""
    if not text:
        raise HTTPException(404, "Không có câu mẫu.")
    try:
        path = await run_in_threadpool(speaking_practice.render_model, s["data"], answer_id, text)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không tạo được audio mẫu: {e}")
    return FileResponse(str(path), media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/speaking/sets/{set_id}/finish")
async def speaking_finish(set_id: int, caller: dict = Depends(require_ielts_beta_user)):
    s = db.get_speaking_set(caller["id"], set_id)
    if not s:
        raise HTTPException(404, "Không tìm thấy đề Speaking.")
    grader = speaking_reflex.grade_set if s["data"].get("mode") in speaking_reflex.MODES else speaking_practice.grade_test
    try:
        result = await run_in_threadpool(grader, _writing_llm(), s["data"], s["answers"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không tổng hợp được kết quả: {e}")
    db.set_speaking_result(caller["id"], set_id, result)
    return _speaking_or_404(caller, set_id)


# ─── Luyện Writing IELTS — thử nghiệm riêng tư (cùng tài khoản "Ôn luyện IELTS") ──
# Sinh đề + chấm từng câu / cả bài bằng Qwen trên GPU (writing_practice.py), lỗi thì
# Groq. Gọi LLM qua run_in_threadpool: một lần chấm mất vài giây, chạy thẳng trong
# route async sẽ chặn event loop — kéo theo mọi stream SSE đang mở.

def _writing_llm():
    return writing_practice.LLM(groq_chat=_groq_chat_with_key_rotation)


def _writing_prompt_or_404(caller: dict, prompt_id: int) -> dict:
    p = db.get_writing_prompt(caller["id"], prompt_id)
    if not p:
        raise HTTPException(404, "Không tìm thấy đề.")
    return p


@app.get("/api/writing/prompts")
async def writing_list_prompts(caller: dict = Depends(require_writing_beta_user)):
    return db.list_writing_prompts(caller["id"])


@app.post("/api/writing/prompts")
async def writing_create_prompt(request: Request, caller: dict = Depends(require_writing_beta_user)):
    body = await request.json()
    task = body.get("task")
    if task not in ("task1", "task2"):
        raise HTTPException(400, "task phải là task1 hoặc task2")
    topic = str(body.get("topicHint") or "")[:120]
    chart_type = str(body.get("chartType") or "")
    if chart_type not in writing_practice.TASK1_TYPES:
        chart_type = ""        # để trống = ngẫu nhiên theo tỉ lệ đề thật
    try:
        data = await run_in_threadpool(writing_practice.generate_prompt, _writing_llm(), task, topic, chart_type)
    except Exception as e:
        raise HTTPException(502, f"Không sinh được đề: {e}")
    return db.create_writing_prompt(caller["id"], task, data)


@app.get("/api/writing/prompts/{prompt_id}")
async def writing_get_prompt(prompt_id: int, caller: dict = Depends(require_writing_beta_user)):
    return _writing_prompt_or_404(caller, prompt_id)


@app.delete("/api/writing/prompts/{prompt_id}")
async def writing_delete_prompt(prompt_id: int, caller: dict = Depends(require_writing_beta_user)):
    if not db.delete_writing_prompt(caller["id"], prompt_id):
        raise HTTPException(404, "Không tìm thấy đề.")
    return {"ok": True}


@app.post("/api/writing/prompts/{prompt_id}/sentence")
async def writing_grade_sentence(prompt_id: int, request: Request, caller: dict = Depends(require_writing_beta_user)):
    body = await request.json()
    text = str(body.get("text") or "").strip()
    step_key = str(body.get("stepKey") or "")
    if not text:
        raise HTTPException(400, "Bạn chưa viết câu nào.")
    if len(text) > 1500:
        raise HTTPException(400, "Câu quá dài — ở chế độ này chỉ luyện 1–2 câu mỗi lần.")
    p = _writing_prompt_or_404(caller, prompt_id)
    data = p["data"]
    steps = data.get("steps") or []
    step = next((s for s in steps if s.get("key") == step_key), None)
    if not step:
        raise HTTPException(400, "Bước luyện không hợp lệ.")
    # Câu mới nhất của từng bước TRƯỚC bước này — làm ngữ cảnh để AI chấm liên kết
    latest = {}
    for a in p["attempts"]:
        if a["kind"] == "sentence":
            latest[a["stepKey"]] = a["text"]
    order = [s["key"] for s in steps]
    previous = [latest[k] for k in order[:order.index(step_key)] if k in latest]
    step_attempts = [a for a in p["attempts"] if a["kind"] == "sentence" and a["stepKey"] == step_key]
    # Nộp lại đúng câu đã chấm (chỉ khác khoảng trắng/hoa thường) → trả lại kết quả cũ,
    # để cùng một câu không bao giờ nhận hai band khác nhau.
    norm = lambda t: " ".join(t.split()).lower()
    # Chỉ dùng lại / so sánh với kết quả chấm cùng thang (rubric) hiện tại.
    cur = [a for a in step_attempts if (a["result"] or {}).get("rubric") == writing_practice.RUBRIC_VERSION]
    same = next((a for a in reversed(cur) if norm(a["text"]) == norm(text)), None)
    if same:
        result = dict(same["result"], repeated=True)
    else:
        last = cur[-1] if cur else None
        try:
            result = await run_in_threadpool(
                writing_practice.grade_sentence, _writing_llm(), data, step, text, previous, last)
        except Exception as e:
            raise HTTPException(502, f"Không chấm được câu: {e}")
    return db.add_writing_attempt(caller["id"], prompt_id, "sentence", step_key, text, result, result.get("model"))


# ─── Luyện viết câu ───────────────────────────────────────────────────────────

@app.get("/api/writing/sentence-sets")
async def sentence_list_sets(caller: dict = Depends(require_writing_beta_user)):
    return db.list_sentence_sets(caller["id"])


@app.post("/api/writing/sentence-sets")
async def sentence_create_set(request: Request, caller: dict = Depends(require_writing_beta_user)):
    """Bộ ~8 câu. words = từ đang ôn (frontend chọn), lồng vào một số câu làm từ bắt buộc."""
    body = await request.json()
    types = [t for t in (body.get("types") or []) if t in sentence_practice.TYPES]
    words = []
    for w in (body.get("words") or [])[:sentence_practice.MAX_WORDS]:
        try:
            wid = int(w.get("id"))
        except (TypeError, ValueError, AttributeError):
            continue
        if wid >= 1 and str(w.get("word") or "").strip() and db.user_owns_vocab(caller["id"], wid):
            words.append({"id": wid, "word": str(w["word"]).strip()[:80], "vietnamese": str(w.get("vietnamese") or "")[:160]})
    try:
        data = await run_in_threadpool(sentence_practice.generate_set, _writing_llm(), types,
                                       str(body.get("topicHint") or "")[:120], words)
    except ValueError as e:
        raise HTTPException(502, str(e))
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(502, f"Không tạo được bộ câu: {e}")
    return db.create_sentence_set(caller["id"], data)


def _sentence_set_or_404(caller: dict, set_id: int) -> dict:
    s = db.get_sentence_set(caller["id"], set_id)
    if not s:
        raise HTTPException(404, "Không tìm thấy bộ câu.")
    return s


@app.get("/api/writing/sentence-sets/{set_id}")
async def sentence_get_set(set_id: int, caller: dict = Depends(require_writing_beta_user)):
    return _sentence_set_or_404(caller, set_id)


@app.delete("/api/writing/sentence-sets/{set_id}")
async def sentence_delete_set(set_id: int, caller: dict = Depends(require_writing_beta_user)):
    if not db.delete_sentence_set(caller["id"], set_id):
        raise HTTPException(404, "Không tìm thấy bộ câu.")
    return {"ok": True}


@app.post("/api/writing/sentence-sets/{set_id}/attempt")
async def sentence_grade(set_id: int, request: Request, caller: dict = Depends(require_writing_beta_user)):
    body = await request.json()
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Bạn chưa viết câu nào.")
    if len(text) > 800:
        raise HTTPException(400, "Câu quá dài — mỗi bài chỉ viết 1 câu.")
    s = _sentence_set_or_404(caller, set_id)
    try:
        item_id = int(body.get("itemId"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Câu không hợp lệ.")
    item = next((i for i in s["data"].get("items") or [] if i.get("id") == item_id), None)
    if not item:
        raise HTTPException(400, "Câu không hợp lệ.")
    # nộp lại đúng câu cũ → trả kết quả cũ (cùng một câu không nhận hai band khác nhau)
    norm = lambda t: " ".join(t.split()).lower()
    same = next((a for a in reversed(s["attempts"]) if a["itemId"] == item_id and norm(a["text"]) == norm(text)), None)
    if same:
        result = dict(same["result"], repeated=True)
    else:
        try:
            result = await run_in_threadpool(sentence_practice.grade, _writing_llm(), item, text)
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(502, f"Không chấm được câu: {e}")
        # dùng đúng từ đang ôn (code thấy có từ + model chấm đúng nghĩa) → tính 1 lần ôn "Nhớ"
        wid = item.get("wordId")
        if wid and result.get("wordUsed") and result["checks"].get("taskFit", 0) >= 2 \
                and not any(e.get("severity") == "major" for e in result.get("errors") or []):
            try:
                result["vocabProgress"] = db.review_vocab(caller["id"], int(wid), 3, "sentence")
            except Exception:
                traceback.print_exc()
    return db.add_sentence_attempt(caller["id"], set_id, item_id, text, result)


@app.post("/api/writing/prompts/{prompt_id}/essay")
async def writing_grade_essay(prompt_id: int, request: Request, caller: dict = Depends(require_writing_beta_user)):
    body = await request.json()
    text = str(body.get("text") or "").strip()
    if len(text.split()) < 20:
        raise HTTPException(400, "Bài viết quá ngắn để chấm (cần ít nhất 20 từ).")
    if len(text) > 12000:
        raise HTTPException(400, "Bài viết quá dài.")
    p = _writing_prompt_or_404(caller, prompt_id)
    try:
        result = await run_in_threadpool(writing_practice.grade_essay, _writing_llm(), p["data"], text)
    except Exception as e:
        raise HTTPException(502, f"Không chấm được bài: {e}")
    return db.add_writing_attempt(caller["id"], prompt_id, "essay", None, text, result, result.get("model"))


# ─── Điểm danh + Tiến độ học sinh + Báo cáo tổng hợp ──────────────────────────

VN_TZ = _tz(timedelta(hours=7))          # Việt Nam không có DST nên offset cố định là chính xác
ATTENDANCE_NOTIFY_DELAY_MIN = 90         # lớp không có lịch hôm đó → 1 giờ 30 sau khi điểm danh


def _attendance_deadline(cls: dict, date_str: str, now):
    """Bao giờ được gửi báo cáo điểm danh của buổi `date_str`?

    Hết tiết học theo lịch lớp (vd 19:30–21:00 → 21:00). Ngày đó lớp không có lịch,
    hoặc giáo viên điểm danh bù khi tiết đã tan → 1 giờ 30 kể từ bây giờ."""
    fallback = now + timedelta(minutes=ATTENDANCE_NOTIFY_DELAY_MIN)
    try:
        day = datetime.strptime(date_str, "%Y-%m-%d").date()
    except Exception:
        return fallback
    # dayOfWeek trong lịch lớp: 1=Thứ 2 … 7=Chủ nhật (khớp scheduleInfoForDate ở frontend)
    iso_dow = day.isoweekday()
    slot = next((s for s in (cls.get("schedule") or []) if s.get("dayOfWeek") == iso_dow), None)
    end_time = (slot or {}).get("endTime")
    if not end_time:
        return fallback
    try:
        hh, mm = [int(x) for x in str(end_time).split(":")[:2]]
        end_dt = datetime(day.year, day.month, day.day, hh, mm, tzinfo=VN_TZ)
    except Exception:
        return fallback
    # Tiết đã tan trước cả lúc điểm danh (điểm danh muộn/bù) → vẫn chờ 1h30 cho GV sửa
    return end_dt if end_dt > now else fallback


def _schedule_attendance_notif(cls: dict, date_str: str, session: dict, now) -> None:
    """Hẹn giờ gửi báo cáo cho buổi điểm danh vừa lưu.

    - Chưa hẹn lần nào → hẹn theo giờ tan tiết (hoặc +1h30).
    - Đã gửi báo cáo rồi mà danh sách vắng đổi → hẹn lại sau 1h30 để gửi bản "cập nhật".
    - Sửa nhiều lần TRƯỚC hạn → không đụng gì: vẫn đúng một thông báo, nội dung lấy
      theo danh sách vắng cuối cùng lúc tới hạn.
    """
    absentees = sorted(session.get("newAbsentees") or [])
    if not session.get("notifyAfter"):
        db.set_attendance_notify_after(session["id"], _attendance_deadline(cls, date_str, now))
    elif session.get("notifiedAt") and absentees != sorted(session.get("notifiedAbsentees") or []):
        db.set_attendance_notify_after(
            session["id"], now + timedelta(minutes=ATTENDANCE_NOTIFY_DELAY_MIN))

@app.post("/api/classes/{cls_id}/attendance")
async def submit_attendance_endpoint(cls_id: str, request: Request, caller: dict = Depends(require_auth)):
    body = await request.json()
    cls = db.get_class(cls_id)
    if not cls:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    teacher_id = caller["id"]
    if not _is_class_teacher(cls, teacher_id):
        return JSONResponse({"error": "Không có quyền điểm danh lớp này"}, status_code=403)
    date = (body.get("date") or "").strip()
    if not date:
        return JSONResponse({"error": "Thiếu ngày điểm danh"}, status_code=400)
    records = body.get("records") or []

    session = db.upsert_attendance_session(
        _cls_id(), cls_id, cls.get("name", ""), date, teacher_id, records)

    # KHÔNG gửi báo cáo ngay: giáo viên còn sửa trong buổi (học sinh tới muộn, xin
    # phép sau) nên mỗi lần lưu mà bắn một thông báo là dội quản trị. Chỉ hẹn giờ:
    #   - chưa hẹn lần nào  → hẹn theo giờ tan tiết (hoặc +90 phút, xem _attendance_deadline)
    #   - đã gửi báo cáo rồi mà danh sách vắng đổi → hẹn lại để gửi 1 bản "cập nhật"
    # Sửa nhiều lần TRƯỚC mốc thì giữ nguyên hạn cũ — vẫn chỉ đúng một thông báo,
    # nội dung lấy theo danh sách vắng cuối cùng lúc tới hạn.
    _schedule_attendance_notif(cls, date, session, datetime.now(_tz.utc))
    return db.get_attendance_session(cls_id, date) or session


@app.get("/api/classes/{cls_id}/attendance")
async def get_attendance_endpoint(cls_id: str, date: str = None):
    if not date:
        return JSONResponse({"error": "Thiếu ngày"}, status_code=400)
    return db.get_attendance_session(cls_id, date)


@app.get("/api/classes/{cls_id}/attendance/history")
async def attendance_history_endpoint(cls_id: str, limit: int = 30):
    return db.list_attendance_sessions(cls_id, limit)


@app.get("/api/classes/{cls_id}/progress")
async def class_progress_endpoint(cls_id: str, caller: dict = Depends(require_auth)):
    cls = db.get_class(cls_id)
    if not cls:
        return JSONResponse({"error": "Không tìm thấy lớp"}, status_code=404)
    if not _is_class_teacher(cls, caller["id"]):
        return JSONResponse({"error": "Không có quyền xem tiến độ lớp này"}, status_code=403)

    attend_stats = db.class_attendance_stats(cls_id)
    attend_detail = db.class_attendance_detail(cls_id)
    now = datetime.now(_tz.utc)

    def _parse(iso):
        try:
            return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        except Exception:
            return None

    per_student = {}
    for m in cls.get("members", []):
        sid = str(m.get("userId"))
        attendance = dict(attend_stats.get(sid) or
                          {"total": 0, "coMat": 0, "vang": 0, "tre": 0, "phep": 0, "rate": None})
        attendance["detail"] = attend_detail.get(sid, [])
        per_student[sid] = {
            "studentId": sid, "studentName": m.get("name", ""),
            "attendance": attendance,
            "assignments": {"submitted": 0, "total": 0, "missed": []},
            "scoreHistory": [],
        }

    for asgn in cls.get("assignments", []):
        asgn_subject = asgn.get("subject") or cls.get("subject")
        member_ids = [str(m.get("userId")) for m in cls.get("members", [])
                      if not asgn_subject or (m.get("subject") or cls.get("subject")) == asgn_subject]
        if asgn.get("examId"):
            submitted_by = {str(s.get("studentId")): s
                            for s in db.get_submissions_for_assignment(cls_id, asgn["id"])}
        else:
            submitted_by = {str(s.get("studentId")): s for s in asgn.get("submissions", [])}
        close_dt = _parse(asgn.get("closeTime") or asgn.get("dueDate"))
        is_over = bool(close_dt and now > close_dt)
        for sid in member_ids:
            st = per_student.get(sid)
            if not st:
                continue
            st["assignments"]["total"] += 1
            sub = submitted_by.get(sid)
            if sub:
                st["assignments"]["submitted"] += 1
                score, max_score = sub.get("score"), sub.get("maxScore")
                if score is not None and max_score:
                    st["scoreHistory"].append({
                        "title": asgn.get("title", ""), "date": sub.get("submittedAt"),
                        "score": score, "maxScore": max_score,
                    })
            elif is_over:
                st["assignments"]["missed"].append({
                    "title": asgn.get("title", ""),
                    "date": asgn.get("closeTime") or asgn.get("dueDate"),
                })

    for st in per_student.values():
        st["scoreHistory"].sort(key=lambda x: x.get("date") or "")

    return {"students": list(per_student.values())}


def _report_date_range(date_from: str = None, date_to: str = None):
    """Mốc lọc theo created_at. Client gửi ISO đầy đủ — nửa đêm THEO GIỜ MÁY người
    dùng đã quy về UTC — nên "hôm nay" không bị lệch 7 tiếng như khi cắt theo ngày UTC.
    Vẫn nhận dạng 'YYYY-MM-DD' cho tiện gọi tay: khi đó `to` lùi sang 00:00 ngày kế
    tiếp để "đến ngày X" bao trọn cả ngày X (điều kiện là created_at < to)."""
    def _one(s, end=False):
        if not s:
            return None
        s = str(s)
        if len(s) == 10:
            try:
                d = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=_tz.utc)
            except Exception:
                return None
            return d + timedelta(days=1) if end else d
        return _parse_iso(s)
    return _one(date_from), _one(date_to, end=True)


_REPORT_STATUSES = ("moi", "da_xu_ly")
_REPORT_LABELS = {"vang_hoc": "Vắng học", "bo_bai": "Bỏ bài", "diem_thap": "Điểm thấp"}


def _report_context(r: dict) -> str:
    """Tên bài tập / buổi học liên quan. Báo cáo cũ chưa có cột `context` thì lấy
    phần sau dấu ':' trong tiêu đề ("Bỏ bài: <tên bài>")."""
    if r.get("context"):
        return r["context"]
    title = r.get("title") or ""
    _, sep, rest = title.partition(": ")
    return rest if sep else ""


def _strip_repeats(r: dict) -> str:
    """Cắt phần lặp khỏi `detail` của báo cáo CŨ ("Học sinh X không nộp bài 'Y'
    (lớp Z)…") — tên học sinh và lớp đã có cột riêng. Cắt theo đúng giá trị của
    chính dòng đó chứ không đoán mò câu chữ."""
    t = r.get("detail") or ""
    if r.get("studentName"):
        t = t.replace(f"Học sinh {r['studentName']} ", "")
    if r.get("className"):
        t = t.replace(f"(lớp {r['className']})", "").replace(f"của lớp {r['className']}", "")
    # Cắt xong hay còn lại khoảng trắng lửng trước dấu câu: " , dưới ngưỡng" → ", dưới ngưỡng"
    t = " ".join(t.split()).replace(" ,", ",").replace(" .", ".").strip().strip(",")
    return t[0].upper() + t[1:] if t else ""


def _report_summary(r: dict) -> str:
    """CHUYỆN GÌ đã xảy ra, nói gọn. Tên bài/buổi liên quan nằm ở cột riêng
    (_report_context) nên không nhắc lại ở đây; tên học sinh, lớp, ngày cũng vậy."""
    if r["type"] == "diem_thap":
        # detail của dòng mới đã là "25% — dưới ngưỡng 50% của lớp"; dòng cũ thì
        # cắt bớt phần lặp. Điểm số nằm ở cột "Điểm" riêng nên không lặp ở đây.
        return _strip_repeats(r) or "Dưới ngưỡng điểm của lớp"
    if r["type"] == "bo_bai":
        return "Không nộp bài đúng hạn"
    if r["type"] == "vang_hoc":
        return (r.get("note") or "").strip() or _strip_repeats(r) or "Vắng không phép"
    return _strip_repeats(r) or r.get("title") or ""


def _report_student_message(r: dict) -> str:
    """Lời nhắc gửi CHO CHÍNH học sinh — xưng hô ngôi thứ hai, không phải câu mô tả
    ngôi thứ ba dành cho admin đọc."""
    ctx = _report_context(r)
    if r["type"] == "bo_bai":
        return f"Bạn chưa nộp bài “{ctx}” đúng hạn." if ctx else "Bạn có một bài chưa nộp đúng hạn."
    if r["type"] == "diem_thap":
        score = ""
        if r.get("score") is not None and r.get("maxScore"):
            score = f" ({_round2(r['score'])}/{_round2(r['maxScore'])} điểm)"
        return (f"Bài “{ctx}”{score} của bạn dưới ngưỡng điểm của lớp. Hãy xem lại bài và hỏi giáo viên nếu cần."
                if ctx else f"Bạn có một bài{score} dưới ngưỡng điểm của lớp.")
    if r["type"] == "vang_hoc":
        note = (r.get("note") or "").strip()
        base = f"Bạn vắng {ctx.lower()}." if ctx else "Bạn vắng một buổi học."
        return f"{base} Ghi chú của giáo viên: {note}" if note else base
    return _report_summary(r)


@app.get("/api/admin/reports")
async def admin_reports_endpoint(type: str = None, classId: str = None,
                                  limit: int = 50, offset: int = 0,
                                  q: str = None, dateFrom: str = None, dateTo: str = None,
                                  status: str = None,
                                  caller: dict = Depends(require_super_admin)):
    d_from, d_to = _report_date_range(dateFrom, dateTo)
    return db.list_reports(
        type_=type, class_id=classId, limit=limit, offset=offset,
        q=(q or "").strip() or None, date_from=d_from, date_to=d_to,
        status=status if status in _REPORT_STATUSES else None,
    )


@app.post("/api/admin/reports/mark")
async def admin_reports_mark(request: Request, caller: dict = Depends(require_super_admin)):
    """Đánh dấu nhiều báo cáo đã xử lý / mở lại. body: { ids: [...], status: 'da_xu_ly'|'moi' }"""
    body = await request.json()
    ids = [str(i) for i in (body.get("ids") or []) if i]
    status = body.get("status")
    if status not in _REPORT_STATUSES:
        return JSONResponse({"error": "Trạng thái không hợp lệ"}, status_code=400)
    if not ids:
        return JSONResponse({"error": "Chưa chọn báo cáo nào"}, status_code=400)
    n = db.mark_reports(ids, status, caller["id"])
    return {"ok": True, "updated": n, "status": status}


@app.post("/api/admin/reports/notify")
async def admin_reports_notify(request: Request, caller: dict = Depends(require_super_admin)):
    """Gửi nhắc nhở tới HỌC SINH của các báo cáo được chọn (hệ thống chưa có tài
    khoản phụ huynh, nên người nhận là chính học sinh). body: { ids: [...], message? }"""
    body = await request.json()
    ids = [str(i) for i in (body.get("ids") or []) if i]
    extra = (body.get("message") or "").strip()
    if not ids:
        return JSONResponse({"error": "Chưa chọn báo cáo nào"}, status_code=400)

    sent = 0
    for r in db.get_reports_by_ids(ids):
        if not r.get("studentId"):
            continue
        kind = _REPORT_LABELS.get(r["type"], "Nhắc nhở")
        ctx = _report_context(r)
        _notify({
            "id": _cls_id(), "type": "nhac_nho",
            "targetUserId": str(r["studentId"]),
            "classId": r.get("classId"), "className": r.get("className", ""),
            "assignmentId": "",
            "title": f"Nhắc nhở: {kind}" + (f" — {ctx}" if ctx else ""),
            "message": extra or _report_student_message(r),
            "createdAt": _now_iso(), "read": False,
        })
        sent += 1
    return {"ok": True, "sent": sent}


@app.get("/api/admin/reports/export")
async def admin_reports_export(type: str = None, classId: str = None,
                                q: str = None, dateFrom: str = None, dateTo: str = None,
                                status: str = None,
                                caller: dict = Depends(require_super_admin)):
    """Xuất báo cáo đã lọc ra CSV (mở trực tiếp bằng Excel).
    Có BOM UTF-8 để Excel trên Windows không vỡ tiếng Việt."""
    import csv
    import io

    d_from, d_to = _report_date_range(dateFrom, dateTo)
    rows = db.list_reports_for_export(
        type_=type, class_id=classId, q=(q or "").strip() or None,
        date_from=d_from, date_to=d_to,
        status=status if status in _REPORT_STATUSES else None,
    )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Loại", "Học sinh", "Mã HS", "Lớp", "Nội dung", "Liên quan",
                "Điểm", "Thời gian", "Trạng thái"])
    for r in rows:
        score = ""
        if r.get("score") is not None and r.get("maxScore"):
            score = f"{_round2(r['score'])}/{_round2(r['maxScore'])}"
        created = (r.get("createdAt") or "").replace("T", " ")[:16]
        w.writerow([
            _REPORT_LABELS.get(r["type"], r["type"]), r.get("studentName", ""), r.get("studentId", ""),
            r.get("className", ""), _report_summary(r), _report_context(r),
            score, created,
            "Đã xử lý" if r.get("status") == "da_xu_ly" else "Chưa xử lý",
        ])
    stamp = datetime.now(_tz.utc).strftime("%Y%m%d")
    return StreamingResponse(
        io.BytesIO("﻿".encode("utf-8") + buf.getvalue().encode("utf-8")),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="bao-cao-{stamp}.csv"'},
    )


_REPORT_SCAN_INTERVAL = 900  # 15 phút


async def _report_scanner_loop():
    while True:
        try:
            _scan_overdue_assignments()
        except Exception as e:
            print(f"[report-scanner] error: {e}")
        try:
            _scan_pending_attendance_notifs()
        except Exception as e:
            print(f"[attendance-notifier] error: {e}")
        try:
            db.purge_expired_image_convert_sessions()
        except Exception as e:
            print(f"[image-convert] purge error: {e}")
        await asyncio.sleep(_REPORT_SCAN_INTERVAL)


def _scan_pending_attendance_notifs() -> None:
    """Gửi báo cáo điểm danh đã tới hạn (hết tiết học, hoặc 1h30 sau khi điểm danh).

    Nội dung lấy theo danh sách vắng MỚI NHẤT nên giáo viên sửa bao nhiêu lần trước
    mốc cũng chỉ ra đúng một thông báo. Sửa sau khi đã gửi mà danh sách đổi thì
    submit_attendance_endpoint hẹn lại → ở đây gửi thêm một bản "cập nhật"."""
    now = datetime.now(_tz.utc)
    for sess in db.list_due_attendance_notifs(now):
        absentees = [a for a in (sess.get("absentees") or []) if a]
        first_time = sess.get("notifiedAt") is None
        cls_name, date = sess.get("className", ""), sess.get("sessionDate", "")

        if first_time:
            # Không có ai vắng thì không làm phiền quản trị — vẫn đánh dấu đã xử lý
            # để buổi đó không bị quét đi quét lại mãi.
            if absentees:
                title   = f"Báo cáo điểm danh lớp {cls_name} ngày {date}"
                message = f"{len(absentees)} học sinh vắng: {', '.join(absentees)}"
            else:
                title = message = None
        else:
            title = f"Cập nhật điểm danh lớp {cls_name} ngày {date}"
            message = (f"Giáo viên đã sửa — {len(absentees)} học sinh vắng: {', '.join(absentees)}"
                       if absentees else "Giáo viên đã sửa — không còn học sinh vắng.")

        if title:
            for adm in db.get_super_admins():
                _notify({
                    # classId=None: thông báo cho SUPER ADMIN, không phải học sinh của lớp
                    # (super admin không phải "member" của lớp) — để trống để NotificationBell
                    # không cố mở lớp qua luồng "Lớp của tôi" (chỉ dành cho học sinh) khi bấm vào.
                    "id": _cls_id(), "type": "attendance",
                    "targetUserId": str(adm.get("id")), "classId": None,
                    "className": cls_name, "assignmentId": "",
                    "title": title, "message": message,
                    "createdAt": _now_iso(), "read": False,
                })
        db.mark_attendance_notified(sess["id"], absentees, now)


def _scan_overdue_assignments() -> None:
    """Quét định kỳ: bài tập/đề đã quá hạn nộp → học sinh chưa nộp (bỏ bài) hoặc điểm dưới
    ngưỡng của lớp (điểm thấp) được ghi vào bảng reports + báo cho super admin. Idempotent
    qua cờ assignment['reportScanned'] + unique index (type,ref_id,student_id) trên reports."""
    now = datetime.now(_tz.utc)

    def _parse(iso):
        try:
            return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        except Exception:
            return None

    for cls in db.list_all_classes():
        cls_id, class_name = cls["id"], cls.get("name", "")
        threshold = (cls.get("settings") or {}).get("lowScoreThreshold")
        if threshold is None:
            threshold = 50
        scanned_ids = set()
        for asgn in cls.get("assignments") or []:
            if asgn.get("reportScanned"):
                continue
            close_dt = _parse(asgn.get("closeTime") or asgn.get("dueDate"))
            if not close_dt or close_dt > now:
                continue
            asgn_subject = asgn.get("subject") or cls.get("subject")
            members = [m for m in cls.get("members", [])
                       if not asgn_subject or (m.get("subject") or cls.get("subject")) == asgn_subject]
            if asgn.get("examId"):
                submitted_by = {str(s.get("studentId")): s
                                for s in db.get_submissions_for_assignment(cls_id, asgn["id"])}
            else:
                submitted_by = {str(s.get("studentId")): s for s in asgn.get("submissions", [])}

            missed, low_score = [], []
            for m in members:
                sid = str(m.get("userId"))
                sub = submitted_by.get(sid)
                if not sub:
                    # detail = thông tin THÊM; tên học sinh/lớp/ngày đã có cột riêng
                    # trong bảng báo cáo nên không lặp lại ở đây.
                    if db.add_report({
                        "id": _cls_id(), "type": "bo_bai", "classId": cls_id, "className": class_name,
                        "studentId": sid, "studentName": m.get("name", ""), "refId": asgn["id"],
                        "title": f"Bỏ bài: {asgn.get('title','')}",
                        "detail": "Không nộp bài đúng hạn",
                        "context": asgn.get("title", ""),
                    }):
                        missed.append(m.get("name", ""))
                else:
                    score, max_score = sub.get("score"), sub.get("maxScore")
                    if score is not None and max_score:
                        pct = score / max_score * 100
                        if pct < threshold:
                            if db.add_report({
                                "id": _cls_id(), "type": "diem_thap", "classId": cls_id, "className": class_name,
                                "studentId": sid, "studentName": m.get("name", ""), "refId": asgn["id"],
                                "title": f"Điểm thấp: {asgn.get('title','')}",
                                "detail": f"{pct:.0f}% — dưới ngưỡng {threshold}% của lớp",
                                "context": asgn.get("title", ""),
                                "score": score, "maxScore": max_score,
                            }):
                                low_score.append(f"{m.get('name','')} ({score}/{max_score})")
            scanned_ids.add(asgn["id"])
            if missed or low_score:
                parts = []
                if missed: parts.append(f"{len(missed)} bỏ bài: {', '.join(missed)}")
                if low_score: parts.append(f"{len(low_score)} điểm thấp: {', '.join(low_score)}")
                for adm in db.get_super_admins():
                    _notify({
                        # classId=None: thông báo cho super admin — xem giải thích ở notif "attendance" phía trên.
                        "id": _cls_id(), "type": "report",
                        "targetUserId": str(adm.get("id")), "classId": None,
                        "className": class_name, "assignmentId": asgn["id"],
                        "title": f"Báo cáo bài tập: {asgn.get('title','')} — lớp {class_name}",
                        "message": " · ".join(parts),
                        "createdAt": _now_iso(), "read": False,
                    })
        if scanned_ids:
            def mutate(c, ids=scanned_ids):
                for a in c.get("assignments", []):
                    if a.get("id") in ids:
                        a["reportScanned"] = True
            db.update_class_atomic(cls_id, mutate)


# ─── End Class management ─────────────────────────────────────────────────────


# ─── Class document upload ────────────────────────────────────────────────────

CLASS_DOCS_DIR = Path(__file__).parent / "class_docs"
CLASS_DOCS_DIR.mkdir(parents=True, exist_ok=True)

_MAX_CLASS_DOC_BYTES = 50 * 1024 * 1024   # 50 MB / tài liệu


@app.post("/api/class-documents/upload")
async def upload_class_document(file: UploadFile = File(...)):
    """Upload tài liệu cho lớp học."""
    original_name = file.filename or "document"
    safe_name = "".join(c if (c.isalnum() or c in "._- ") else "_" for c in original_name)
    doc_id = str(uuid.uuid4())[:8]
    filename = f"{doc_id}_{safe_name}"
    dest = CLASS_DOCS_DIR / filename
    content = await file.read()
    if len(content) > _MAX_CLASS_DOC_BYTES:
        return JSONResponse({"error": "Tài liệu quá lớn (tối đa 50 MB)."}, status_code=413)
    dest.write_bytes(content)
    mime = file.content_type or "application/octet-stream"
    return {
        "id": doc_id,
        "name": original_name,
        "filename": filename,
        "url": f"/class-docs/{filename}",
        "mimeType": mime,
        "size": len(content),
        "uploadedAt": _now_iso(),
    }


@app.delete("/api/class-documents/{filename}")
async def delete_class_document(filename: str):
    """Xóa tài liệu lớp học."""
    # Prevent path traversal
    safe = Path(filename).name
    target = CLASS_DOCS_DIR / safe
    if target.exists():
        target.unlink()
    return {"ok": True}


# ─── End Class document upload ───────────────────────────────────────────────

# ─── Submission image upload (bài làm tự luận) ───────────────────────────────

UPLOADS_DIR = Path(__file__).parent / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif"}
_MAX_UPLOAD_BYTES = 15 * 1024 * 1024   # 15 MB / ảnh (ảnh chụp điện thoại)


@app.post("/api/submissions/upload")
async def upload_submission_image(file: UploadFile = File(...)):
    """Học sinh upload ảnh bài làm tự luận (chụp / thư viện / kéo thả).
    Trả về URL để lưu trong answers của bài nộp."""
    original = file.filename or "anh.jpg"
    ext = Path(original).suffix.lower()
    if ext not in _IMG_EXTS:
        ext = ".jpg"
    content = await file.read()
    if not content:
        return JSONResponse({"error": "Tệp rỗng."}, status_code=400)
    if len(content) > _MAX_UPLOAD_BYTES:
        return JSONResponse({"error": "Ảnh quá lớn (tối đa 15 MB)."}, status_code=413)
    filename = f"{uuid.uuid4().hex[:16]}{ext}"
    (UPLOADS_DIR / filename).write_bytes(content)
    return {
        "url":  f"/uploads/{filename}",
        "name": original,
        "size": len(content),
    }


@app.delete("/api/submissions/upload/{filename}")
async def delete_submission_image(filename: str):
    """Xóa ảnh bài làm đã upload (khi học sinh bỏ ảnh trước lúc nộp)."""
    safe = Path(filename).name
    target = UPLOADS_DIR / safe
    if target.exists():
        target.unlink()
    return {"ok": True}

# ─── End submission image upload ─────────────────────────────────────────────

# ─── Exercise Solver ─────────────────────────────────────────────────────────

import re as _re
import base64 as _base64

GROQ_SOLVER_MODEL = "qwen/qwen3.8-27b"  # llama-4-maverick bị Groq gỡ 16/09/2026 (giải bài chết hẳn vì dòng này)

def _fix_json_escapes(s):
    """Fix LaTeX backslashes trong JSON string từ LLM.

    - Luôn giữ: \\" \\\\ \\/ và \\uXXXX (4 hex digit đúng).
    - \\b \\f \\n \\r \\t: chỉ giữ khi KHÔNG theo sau bởi chữ cái.
        VD: \\n ở cuối dòng = newline (giữ),
            \\nabla \\neq \\right \\rfloor \\text \\theta = LaTeX (double).
            \\frac \\flat \\forall \\beta \\binom = LaTeX (double).
    - Mọi trường hợp khác: double → \\\\frac \\\\sqrt \\\\lfloor ...
    """
    _keep_always = set('"\\/')
    _keep_if_not_alpha = set('bfnrt')
    result = []
    i = 0
    while i < len(s):
        if s[i] == '\\' and i + 1 < len(s):
            next_ch = s[i + 1]
            if next_ch in _keep_always:
                result.append(s[i])
                result.append(next_ch)
                i += 2
            elif next_ch in _keep_if_not_alpha:
                lookahead = s[i + 2] if i + 2 < len(s) else ''
                if lookahead.isalpha():
                    # LaTeX: \\nabla \\neq \\right \\rfloor \\text \\theta → double
                    result.append('\\\\')
                    i += 1
                else:
                    # JSON whitespace không theo sau chữ cái → giữ nguyên
                    result.append(s[i])
                    result.append(next_ch)
                    i += 2
            elif next_ch == 'u':
                hex_part = s[i+2:i+6]
                if len(hex_part) == 4 and all(c in '0123456789abcdefABCDEF' for c in hex_part):
                    result.append(s[i])
                    result.append(next_ch)
                    i += 2
                else:
                    # \\url \\underbrace v.v. → double, giữ lại 'u'
                    result.append('\\\\')
                    i += 1
            else:
                # \\frac \\sqrt \\lfloor \\left \\cdot \\beta \\f \\b → double
                result.append('\\\\')
                i += 1
        else:
            result.append(s[i])
            i += 1
    return ''.join(result)


def _robust_json_loads(raw: str):
    """Multi-fallback JSON parser cho response từ AI.

    Thử theo thứ tự:
      1. json.loads trực tiếp
      2. repair_truncated_json (đóng dấu ngoặc bị cắt)
      3. ast.literal_eval  — xử lý single-quote Python-style dict
      4. Thêm dấu nháy kép quanh key chưa được quote  {key: val} → {"key": val}
      5. Kết hợp (4) + (2)
      6. Tìm block JSON lớn nhất trong text (AI hay thêm lời giải thích trước/sau)
    """
    import ast as _ast

    if not raw or not raw.strip():
        raise json.JSONDecodeError("Empty input", raw or "", 0)

    def _quote_keys(s):
        return _re.sub(
            r'(?<=[{\[,])\s*([A-Za-z_]\w*)\s*(?=\s*:(?!\s*:))',
            r'"\1"', s
        )

    # 1. Standard
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # 2. Repair truncated
    try:
        return json.loads(repair_truncated_json(raw))
    except json.JSONDecodeError:
        pass

    # 3. Python literal (single-quote keys/values)
    try:
        obj = _ast.literal_eval(raw)
        if isinstance(obj, (dict, list)):
            return obj
    except Exception:
        pass

    # 4. Add double-quotes around unquoted keys
    try:
        return json.loads(_quote_keys(raw))
    except json.JSONDecodeError:
        pass

    # 5. Quote keys + repair truncated
    try:
        return json.loads(repair_truncated_json(_quote_keys(raw)))
    except json.JSONDecodeError:
        pass

    # 6. Extract largest {...} or [...] block embedded in text
    for pat in (r'\{[\s\S]*\}', r'\[[\s\S]*\]'):
        m = _re.search(pat, raw)
        if m and m.group() != raw:
            candidate = m.group()
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass
            try:
                return json.loads(repair_truncated_json(candidate))
            except json.JSONDecodeError:
                pass
            try:
                return json.loads(_quote_keys(candidate))
            except json.JSONDecodeError:
                pass

    raise json.JSONDecodeError("All JSON parse attempts failed", raw, 0)


def _safe_json_loads(text):
    """Parse JSON từ phản hồi AI, tự động fix LaTeX backslash."""
    text = _re.sub(r'```(?:json)?\s*', '', text).strip()
    m = _re.search(r'\{[\s\S]*\}', text)
    if not m:
        raise ValueError("Không trích xuất được JSON từ phản hồi AI")
    raw = m.group()
    try:
        return _robust_json_loads(raw)
    except (json.JSONDecodeError, Exception):
        return json.loads(_fix_json_escapes(raw))


_SOLVER_SUBJECT_LABELS = {"toan": "Toán", "ly": "Vật lý", "hoa": "Hóa học"}


def _build_solve_prompt(exercise, subject="toan"):
    label = _SOLVER_SUBJECT_LABELS.get(subject, "Toán")
    exercise_section = (
        f'Bài tập:\n"""\n{exercise}\n"""'
        if exercise
        else "(Xem hình ảnh đính kèm — đọc toàn bộ đề bài từ ảnh)"
    )
    geometry_block = ""
    if subject == "toan":
        geometry_block = """

Khi is_geometry=true, geometry_data PHẢI có đúng định dạng:
{
  "points": [{"id": "A", "x": 0.0, "y": 0.0, "z": 0.0}],
  "segments": [{"from": "A", "to": "B", "dashed": false}],
  "faces": [{"id": "f1", "points": ["A","B","C"], "style": {"fill": "#4dabf7", "opacity": 0.3, "stroke": "#1971c2"}}],
  "midpoints": [{"id": "M", "of": ["A","B"]}],
  "vectors": [],
  "labels": []
}

Quy ước tọa độ: x=ngang, y=cao (lên trên), z=sâu. Cạnh bị che dùng "dashed": true.
Đặt hình vào vùng tọa độ hợp lý, mô tả ĐÚNG hình trong đề bài."""
    is_geometry_hint = (
        "<true nếu bài liên quan đến hình không gian 3D, ngược lại false>"
        if subject == "toan" else "<luôn luôn false>"
    )
    geometry_data_hint = (
        "<object vẽ hình nếu is_geometry=true, ngược lại null>"
        if subject == "toan" else "<luôn luôn null>"
    )
    return f"""Bạn là giáo viên {label} THPT Việt Nam. Phân tích bài tập {label.lower()} và trả lời CHÍNH XÁC bằng JSON.

{exercise_section}

Trả lời bằng JSON thuần túy (không có ```json, không giải thích ngoài JSON):
{{
  "is_geometry": {is_geometry_hint},
  "geometry_data": {geometry_data_hint},
  "theory": [
    {{"title": "Tên định lý/công thức/khái niệm", "content": "Giải thích, dùng LaTeX $...$ hoặc $$...$$"}}
  ],
  "steps": [
    {{"title": "Bước N: tiêu đề", "content": "Nội dung chi tiết, dùng LaTeX cho mọi công thức"}}
  ]
}}{geometry_block}
theory: 3-5 kiến thức quan trọng. steps: 4-8 bước giải chi tiết. Dùng LaTeX cho TẤT CẢ công thức."""


def _build_verify_prompt(exercise, draft_steps, subject="toan"):
    label = _SOLVER_SUBJECT_LABELS.get(subject, "Toán")
    steps_text = json.dumps(draft_steps, ensure_ascii=False, indent=2)
    exercise_section = (
        f'Bài tập:\n"""\n{exercise}\n"""'
        if exercise
        else "(Bài tập từ hình ảnh đính kèm)"
    )
    return f"""Bạn là giáo viên {label} THPT Việt Nam. Nhiệm vụ: kiểm tra lời giải bên dưới và trả về bản đã sửa lỗi.

{exercise_section}

Lời giải cần kiểm tra:
{steps_text}

Hãy:
1. Đọc kỹ từng bước, kiểm tra tính đúng đắn của phép tính, công thức, logic.
2. Sửa bất kỳ lỗi nào (sai công thức, sai tính toán, thiếu bước, bước dư thừa).
3. Nếu không có lỗi, giữ nguyên nội dung.

Trả lời bằng JSON thuần túy (không có ```json):
{{
  "steps": [
    {{"title": "Bước N: tiêu đề", "content": "Nội dung đã kiểm tra/sửa, dùng LaTeX cho mọi công thức"}}
  ]
}}"""


def _groq_solve_sync(groq_client, exercise, img_b64, mime, subject="toan"):
    prompt_text = _build_solve_prompt(exercise, subject)
    if img_b64:
        user_content = [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{img_b64}"}},
            {"type": "text", "text": prompt_text},
        ]
    else:
        user_content = prompt_text
    resp = groq_client.chat.completions.create(
        model=GROQ_SOLVER_MODEL,
        messages=[{"role": "user", "content": user_content}],
        temperature=0.2,
        max_tokens=4000,
    )
    text = resp.choices[0].message.content.strip()
    result = _safe_json_loads(text)
    gd = result.get("geometry_data")
    if not isinstance(gd, dict) or not isinstance(gd.get("points"), list):
        result["geometry_data"] = None
    return result


def _groq_verify_sync(verify_client, exercise, draft_steps, subject="toan"):
    prompt_text = _build_verify_prompt(exercise, draft_steps, subject)
    resp = verify_client.chat.completions.create(
        model=GROQ_SOLVER_MODEL,
        messages=[{"role": "user", "content": prompt_text}],
        temperature=0.1,
        max_tokens=3000,
    )
    text = resp.choices[0].message.content.strip()
    verified = _safe_json_loads(text)
    return verified.get("steps") or draft_steps


@app.post("/api/solve-exercise")
async def solve_exercise(
    exercise: str = Form(""),
    file: UploadFile = File(None),
    subject: str = Form("toan"),
):
    """GROQ call 1: giải (theory + geometry + steps) → GROQ call 2: verify & fix steps."""
    exercise = exercise.strip()
    if not exercise and file is None:
        return JSONResponse({"error": "Thiếu nội dung bài tập"}, status_code=400)
    if subject not in _SOLVER_SUBJECT_LABELS:
        subject = "toan"

    img_b64 = None
    mime = None
    if file is not None:
        img_bytes = await file.read()
        img_b64 = _base64.b64encode(img_bytes).decode()
        mime = file.content_type or "image/jpeg"

    keys = load_api_keys()
    solve_client = Groq(api_key=keys[0])
    # Dùng key khác (nếu có) cho verify để tránh rate-limit
    verify_client = Groq(api_key=keys[1] if len(keys) > 1 else keys[0])

    try:
        # Call 1: giải toàn bộ
        result = await asyncio.to_thread(_groq_solve_sync, solve_client, exercise, img_b64, mime, subject)

        draft_steps = result.get("steps") or []
        if draft_steps:
            # Call 2: verify & sửa lỗi steps (chạy song song với việc đã có theory/geo)
            verified_steps = await asyncio.to_thread(
                _groq_verify_sync, verify_client, exercise, draft_steps, subject
            )
            result["steps"] = verified_steps

        return result
    except json.JSONDecodeError as e:
        return JSONResponse({"error": f"Lỗi phân tích JSON: {e}"}, status_code=422)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ─── End Exercise Solver ──────────────────────────────────────────────────────

# ─── Chuyển ảnh sang Word / LaTeX (giáo viên trở lên, phiên riêng từng người) ──
IMAGE_CONVERT_MAX_BYTES = 15 * 1024 * 1024
IMAGE_CONVERT_MAX_PAGES = 50


_IMAGE_CONVERT_ID_RE = _re.compile(r"[A-Za-z0-9-]{8,64}")
_IMAGE_CONVERT_EXPIRED = {"error": "Phiên không tồn tại hoặc đã hết hạn."}


def _image_convert_ids_ok(*ids: str) -> bool:
    return all(_IMAGE_CONVERT_ID_RE.fullmatch(i or "") for i in ids)


@app.post("/api/tools/image-convert/recognize")
async def image_convert_recognize(
    file: UploadFile = File(...),
    sessionId: str = Form(...),
    pageId: str = Form(...),
    caller: dict = Depends(require_teacher),
):
    """Mỗi ảnh một request: nhiều ảnh gộp một request sẽ vượt proxy_read_timeout 300s.
    Kết quả được lưu vào phiên ngay, nên đóng tab giữa chừng không mất phần đã xong."""
    if not _image_convert_ids_ok(sessionId, pageId):
        return JSONResponse({"error": "Mã phiên không hợp lệ."}, status_code=400)
    data = await file.read()
    if len(data) > IMAGE_CONVERT_MAX_BYTES:
        return JSONResponse({"error": "Ảnh vượt quá 15 MB."}, status_code=413)
    try:
        result = await asyncio.to_thread(
            image_convert.recognize, data, _groq_chat_with_key_rotation, _GEN_VISION_MODEL)
    except image_convert.ImageConvertError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        print(f"[image-convert] recognize error: {e}")
        return JSONResponse({"error": "Dịch vụ AI đang bận, hãy thử lại sau ít phút."}, status_code=502)
    original = result.pop("original")
    try:
        saved = await asyncio.to_thread(
            db.save_image_convert_page, str(caller["id"]), sessionId, pageId,
            (file.filename or "anh")[:200], original, result)
    except Exception as e:
        print(f"[image-convert] save error: {e}")
        return JSONResponse({"error": "Không lưu được vào phiên, hãy thử lại."}, status_code=500)
    if not saved:
        return JSONResponse(_IMAGE_CONVERT_EXPIRED, status_code=404)
    return result


@app.get("/api/tools/image-convert/sessions")
async def image_convert_sessions(caller: dict = Depends(require_teacher)):
    return await asyncio.to_thread(db.list_image_convert_sessions, str(caller["id"]))


@app.get("/api/tools/image-convert/sessions/{session_id}")
async def image_convert_session(session_id: str, caller: dict = Depends(require_teacher)):
    session = await asyncio.to_thread(db.get_image_convert_session, str(caller["id"]), session_id)
    return session if session else JSONResponse(_IMAGE_CONVERT_EXPIRED, status_code=404)


@app.put("/api/tools/image-convert/sessions/{session_id}/pages/{page_id}")
async def image_convert_update_page(
    session_id: str, page_id: str, request: Request, caller: dict = Depends(require_teacher),
):
    body = await request.json()
    markdown, figures = body.get("markdown"), body.get("figures")
    try:
        await asyncio.to_thread(image_convert.validate_page_edit, markdown, figures)
    except image_convert.ImageConvertError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    saved = await asyncio.to_thread(
        db.update_image_convert_page, str(caller["id"]), session_id, page_id, markdown, figures)
    return {"ok": True} if saved else JSONResponse(_IMAGE_CONVERT_EXPIRED, status_code=404)


@app.delete("/api/tools/image-convert/sessions/{session_id}/pages/{page_id}")
async def image_convert_delete_page(session_id: str, page_id: str, caller: dict = Depends(require_teacher)):
    deleted = await asyncio.to_thread(db.delete_image_convert_page, str(caller["id"]), session_id, page_id)
    return {"ok": True} if deleted else JSONResponse(_IMAGE_CONVERT_EXPIRED, status_code=404)


@app.delete("/api/tools/image-convert/sessions/{session_id}")
async def image_convert_delete_session(session_id: str, caller: dict = Depends(require_teacher)):
    deleted = await asyncio.to_thread(db.delete_image_convert_session, str(caller["id"]), session_id)
    return {"ok": True} if deleted else JSONResponse(_IMAGE_CONVERT_EXPIRED, status_code=404)


@app.post("/api/tools/image-convert/export")
async def image_convert_export(request: Request, caller: dict = Depends(require_teacher)):
    body = await request.json()
    output = body.get("format")
    pages = body.get("pages")
    if output not in ("docx", "mathtype", "latex"):
        return JSONResponse({"error": "Định dạng không hợp lệ."}, status_code=400)
    if not isinstance(pages, list) or not 1 <= len(pages) <= IMAGE_CONVERT_MAX_PAGES \
            or not all(isinstance(p, dict) for p in pages):
        return JSONResponse({"error": f"Cần từ 1 đến {IMAGE_CONVERT_MAX_PAGES} trang."}, status_code=400)
    docx_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    build, media_type, filename = {
        "docx": (image_convert.build_docx, docx_type, "tai-lieu.docx"),
        "mathtype": (image_convert.build_docx_mathtype, docx_type, "tai-lieu-mathtype.docx"),
        "latex": (image_convert.build_latex_zip, "application/zip", "tai-lieu-latex.zip"),
    }[output]
    try:
        content = await asyncio.to_thread(build, pages)
    except image_convert.ImageConvertError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        print(f"[image-convert] export error: {e}")
        return JSONResponse({"error": "Không tạo được file, hãy thử lại."}, status_code=500)
    return Response(content, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})

# ─── End chuyển ảnh ───────────────────────────────────────────────────────────

# ─── Vẽ hình không gian bằng AI (#tools/geo3d) ────────────────────────────────
# Tách khỏi /api/solve-exercise: route kia gọi Groq HAI lần để sinh thêm lý thuyết và
# các bước giải mà tính năng này vứt đi (~7000 token thừa mỗi hình), lại để model tự
# quyết is_geometry trong khi ở đây luôn cần một hình.

# KHÔNG dùng lại GROQ_SOLVER_MODEL: model đó (llama-4-maverick) đã bị Groq gỡ, gọi vào
# là 404. qwen3.8-27b là model CÓ THỊ GIÁC duy nhất còn sống trên tài khoản này tính đến
# 16/09/2026 (openai/gpt-oss-* chỉ nhận chữ, không nhận ảnh).
GEO3D_MODEL = "qwen/qwen3.8-27b"

# Giới hạn tần suất theo user. Đây là route AI ĐẦU TIÊN mở cho học sinh, mà mỗi lượt
# gọi tốn tiền Groq thật, nên không thể để trần như các route AI còn lại.
# Lưu ý: dict trong RAM nên chỉ đúng trong PHẠM VI MỘT WORKER và reset khi khởi động lại.
GEO3D_RATE_MAX     = 8      # số lượt
GEO3D_RATE_WINDOW  = 300    # trong 5 phút
_geo3d_calls: dict = {}


def _geo3d_rate_ok(user_id: str) -> bool:
    now = time.monotonic()
    q = _geo3d_calls.setdefault(str(user_id), deque())
    while q and now - q[0] > GEO3D_RATE_WINDOW:
        q.popleft()
    if len(q) >= GEO3D_RATE_MAX:
        return False
    q.append(now)
    return True


def _groq_geo3d_sync(prompt_text: str, img_b64, mime, retry_hint: str = ""):
    """Một lượt gọi Groq → cảnh đã làm sạch. Ném ValueError khi cảnh không vẽ được."""
    prompt = geo3d_ai.build_geo3d_prompt(prompt_text, has_image=img_b64 is not None,
                                         retry_hint=retry_hint)
    if img_b64:
        content = [
            {"type": "image_url",
             "image_url": {"url": f"data:{mime or 'image/jpeg'};base64,{img_b64}"}},
            {"type": "text", "text": prompt},
        ]
    else:
        content = prompt
    resp = _groq_chat_with_key_rotation(
        model=GEO3D_MODEL,
        messages=[{"role": "user", "content": content}],
        temperature=0.15,
        max_tokens=2500,
    )
    raw = (resp.choices[0].message.content or "").strip()
    if not raw:
        raise ValueError("AI không trả về nội dung.")
    parsed = _safe_json_loads(raw)
    note = ""
    if isinstance(parsed, dict):
        note = str(parsed.get("note") or "").strip()[:300]
        # Model được phép "từ chối" bằng scene: null kèm lý do — chuyển thành ValueError
        # để lên 422 với đúng câu giải thích của nó.
        if parsed.get("scene", True) is None:
            raise ValueError(note or "Đề bài này không dựng được hình không gian.")
    scene, warns = geo3d_ai.validate_geo3d_scene(parsed)
    return scene, note, warns


@app.post("/api/geo3d/generate")
async def geo3d_generate(
    prompt: str = Form(""),
    file: UploadFile = File(None),
    caller: dict = Depends(require_auth),
):
    """Ảnh và/hoặc đề bài → cảnh JSON cho Geo3DViewer vẽ.

    Dùng require_auth chứ KHÔNG dùng require_teacher: học sinh khối 11-12 mới là người
    dùng chính của trang này.
    """
    prompt = (prompt or "").strip()
    if not prompt and file is None:
        return JSONResponse({"error": "Nhập đề bài hoặc tải ảnh lên."}, status_code=400)

    if not _geo3d_rate_ok(caller["id"]):
        return JSONResponse(
            {"error": "Bạn đang tạo hình quá nhanh. Chờ khoảng một phút rồi thử lại."},
            status_code=429)

    img_b64 = mime = None
    if file is not None:
        ext = Path(file.filename or "").suffix.lower()
        if ext and ext not in _IMG_EXTS:
            return JSONResponse(
                {"error": "Định dạng ảnh không hỗ trợ. Dùng JPG, PNG hoặc WEBP."},
                status_code=415)
        img_bytes = await file.read()
        if len(img_bytes) > geo3d_ai.GEO3D_MAX_IMAGE_BYTES:
            return JSONResponse({"error": "Ảnh quá lớn (tối đa 8 MB)."}, status_code=413)
        img_b64 = _base64.b64encode(img_bytes).decode()
        mime = file.content_type or "image/jpeg"

    try:
        try:
            scene, note, warns = await asyncio.to_thread(
                _groq_geo3d_sync, prompt, img_b64, mime)
        except ValueError as first_err:
            # Gọi lại ĐÚNG một lần, nhét lỗi lần trước vào prompt làm gợi ý sửa.
            if not geo3d_ai.GEO3D_RETRY_ON_INVALID:
                raise
            scene, note, warns = await asyncio.to_thread(
                _groq_geo3d_sync, prompt, img_b64, mime, str(first_err))
        return {"scene": scene, "note": note, "warnings": warns}
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=422)
    except json.JSONDecodeError:
        return JSONResponse(
            {"error": "AI chưa dựng được hình từ đề này. Hãy mô tả rõ hơn."},
            status_code=422)
    except Exception as e:
        return JSONResponse({"error": f"Máy chủ AI đang bận: {e}"}, status_code=502)

# ─── End Geo3D AI ─────────────────────────────────────────────────────────────

# ─── AI Generate Questions ────────────────────────────────────────────────────

_GEN_SECTION_PROMPTS = {
    "PHẦN I": (
        "multiple_choice",
        lambda sec, n: (
            f'Tạo đúng {n} câu trắc nghiệm Toán THPT cho {sec}. '
            'Mỗi câu có 4 đáp án A/B/C/D và duy nhất 1 đáp án đúng.\n'
            f'Cấu trúc mỗi phần tử trong mảng "questions":\n'
            f'{{"question_number":1,"section":"{sec}","question_text":"...","choices":{{"A":"...","B":"...","C":"...","D":"..."}},"answer":"A","has_figure":false,"points":0.25}}'
        ),
    ),
    "PHẦN II": (
        "true_false",
        lambda sec, n: (
            f'Tạo đúng {n} câu đúng/sai Toán THPT. '
            'Mỗi câu có đúng 4 mệnh đề (a, b, c, d), mỗi mệnh đề là đúng hoặc sai.\n'
            f'Cấu trúc mỗi phần tử:\n'
            f'{{"question_number":1,"section":"PHẦN II","question_text":"...","sub_questions":[{{"label":"a","text":"...","correct_answer":true}},{{"label":"b","text":"...","correct_answer":false}},{{"label":"c","text":"...","correct_answer":true}},{{"label":"d","text":"...","correct_answer":false}}],"has_figure":false,"points":null}}'
        ),
    ),
    "PHẦN III": (
        "short_answer",
        lambda sec, n: (
            f'Tạo đúng {n} câu trả lời ngắn Toán THPT. '
            'Mỗi câu yêu cầu điền đáp số số học cụ thể.\n'
            f'Cấu trúc mỗi phần tử:\n'
            f'{{"question_number":1,"section":"PHẦN III","question_text":"...","answer":"42","has_figure":false,"points":null}}'
        ),
    ),
    "TIẾNG ANH": (
        "multiple_choice",
        lambda sec, n: (
            f'Tạo đúng {n} câu trắc nghiệm Tiếng Anh THPT. '
            'Mỗi câu có 4 đáp án A/B/C/D và 1 đáp án đúng. Nội dung hoàn toàn bằng Tiếng Anh.\n'
            f'Cấu trúc mỗi phần tử:\n'
            f'{{"question_number":1,"section":"TIẾNG ANH","question_text":"...","choices":{{"A":"...","B":"...","C":"...","D":"..."}},"answer":"A","has_figure":false,"points":0.25}}'
        ),
    ),
    "READING": (
        "multiple_choice",
        lambda sec, n: (
            f'Tạo đúng {n} câu trắc nghiệm đọc hiểu (reading comprehension) Tiếng Anh THPT '
            'bám sát đoạn văn bài đọc đang cho. '
            'Mỗi câu có 4 đáp án A/B/C/D và 1 đáp án đúng. Nội dung hoàn toàn bằng Tiếng Anh.\n'
            f'Cấu trúc mỗi phần tử:\n'
            f'{{"question_number":1,"section":"READING","question_text":"...","choices":{{"A":"...","B":"...","C":"...","D":"..."}},"answer":"A","has_figure":false,"points":0.25}}'
        ),
    ),
    "TỰ LUẬN": (
        "essay",
        lambda sec, n: (
            f'Tạo đúng {n} câu tự luận Toán THPT. Học sinh sẽ trình bày lời giải và giáo viên '
            'chấm tay, nên KHÔNG cần đáp án chi tiết — chỉ cần đề bài rõ ràng, đủ dữ kiện để giải.\n'
            f'Cấu trúc mỗi phần tử trong mảng "questions":\n'
            f'{{"question_number":1,"section":"TỰ LUẬN","question_text":"...","answer":"","has_figure":false,"points":1.0}}\n'
            '"answer" để trống hoặc ghi gợi ý chấm/đáp số rất ngắn gọn (tuỳ chọn, không bắt buộc chính xác).'
        ),
    ),
}


_GEN_VISION_MODEL = "qwen/qwen3.8-27b"  # qwen3.6 bị Groq gỡ 16/09/2026; qwen3.8 là model thị giác duy nhất còn lại
_GEN_TEXT_MODEL   = "openai/gpt-oss-120b"
# Model dự phòng khi _GEN_TEXT_MODEL hết quota: mỗi model có bucket rate-limit riêng trên Groq,
# nên xoay model mới né được giới hạn token/ngày dùng chung giữa các key cùng org.
_GEN_TEXT_MODEL_FALLBACKS = ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]  # llama-3.3-70b bị gỡ 16/09/2026
_GEN_REASONING_MODELS = ("openai/gpt-oss",)


@app.post("/api/generate-questions")
async def generate_questions_api(request: Request):
    import re as _re
    body       = await request.json()
    prompt     = (body.get("prompt") or "").strip()
    section    = body.get("section", "PHẦN I")
    count      = max(1, min(10, int(body.get("count") or 5)))
    image_b64  = body.get("image_b64")   # optional base64 string (no data-URL prefix)
    image_mime = body.get("image_mime", "image/jpeg")

    if not prompt and not image_b64:
        return JSONResponse({"error": "prompt hoặc ảnh là bắt buộc"}, status_code=400)

    if not prompt:
        prompt = "Tạo câu hỏi từ hình ảnh này"

    _, fmt_fn = _GEN_SECTION_PROMPTS.get(section, _GEN_SECTION_PROMPTS["PHẦN I"])
    fmt_desc  = fmt_fn(section, count)

    is_english = section in ("TIẾNG ANH", "READING")
    latex_rule = (
        "" if is_english else
        "- LATEX bắt buộc: mọi ký hiệu toán phải trong $...$, ví dụ $x^2+1$, $\\frac{a}{b}$, $\\int_0^1 f(x)\\,dx$\n"
        "- Biến đơn lẻ cũng cần $: $x$, $n$, $a$\n"
    )
    sys_prompt = (
        f"Bạn là chuyên gia ra đề thi {'Tiếng Anh' if is_english else 'Toán'} THPT Việt Nam.\n"
        f"Yêu cầu:\n"
        f"{latex_rule}"
        f"- Đảm bảo đáp án chính xác, có cơ sở\n"
        f"- Viết câu hỏi rõ ràng, đúng ngữ pháp\n\n"
        f"{fmt_desc}\n\n"
        f"Trả về CHỈ JSON hợp lệ: {{\"questions\": [...]}}"
    )

    try:
        keys = load_api_keys()

        if image_b64:
            # Vision path: ảnh + prompt gộp vào 1 message user
            messages = [{
                "role": "user",
                "content": [
                    {"type": "image_url",
                     "image_url": {"url": f"data:{image_mime};base64,{image_b64}"}},
                    {"type": "text",
                     "text": f"{sys_prompt}\n\nYêu cầu cụ thể: {prompt}"},
                ],
            }]
            models = [_GEN_VISION_MODEL]
        else:
            # Text path
            messages = [
                {"role": "system", "content": sys_prompt},
                {"role": "user",   "content": prompt},
            ]
            models = [_GEN_TEXT_MODEL] + _GEN_TEXT_MODEL_FALLBACKS

        # Xoay vòng qua key dự phòng, rồi model dự phòng, khi bị rate-limit (429)
        resp = None
        last_err = None
        for model in models:
            extra = {"reasoning_effort": "low"} if model.startswith(_GEN_REASONING_MODELS) else {}
            for key in keys:
                try:
                    resp = Groq(api_key=key).chat.completions.create(
                        model=model, messages=messages, max_tokens=4096, temperature=0.7, **extra,
                    )
                    break
                except Exception as e:
                    last_err = e
                    err_str = str(e)
                    if "429" in err_str or "rate_limit" in err_str.lower():
                        continue
                    raise
            if resp is not None:
                break
        if resp is None:
            raise last_err

        raw_full = resp.choices[0].message.content or ""
        raw_full = raw_full.strip()
        # Strip markdown fences
        raw_full = _re.sub(r"^```(?:json)?\s*", "", raw_full).strip()
        raw_full = _re.sub(r"\s*```$", "", raw_full).strip()

        if not raw_full:
            return JSONResponse(
                {"error": "AI trả về phản hồi rỗng", "questions": []}, status_code=500
            )

        def _try_parse_text(text: str):
            """Thử parse JSON từ text bằng nhiều chiến lược, trả về dict hoặc None."""
            if not text or not text.strip():
                return None
            for s in (text, sanitize_json_escapes(text), _fix_json_escapes(text)):
                try:
                    obj = _robust_json_loads(s)
                    # Chuẩn hóa list → dict với key "questions"
                    if isinstance(obj, list):
                        return {"questions": obj}
                    if isinstance(obj, dict):
                        return obj
                except Exception:
                    pass
            return None

        # Thử lần lượt các vùng trích xuất
        data = None

        # A. Full text nguyên bản
        data = _try_parse_text(raw_full)

        # B. Từ ký tự { hoặc [ đầu tiên trở đi
        if data is None:
            m = _re.search(r'[{\[]', raw_full)
            if m:
                data = _try_parse_text(raw_full[m.start():])

        # C. Block {...} lớn nhất (tìm từ phải sang trái để lấy outermost)
        if data is None:
            # Tìm vị trí { cuối cùng đóng được thành JSON hợp lệ
            for m in _re.finditer(r'\{', raw_full):
                candidate = raw_full[m.start():]
                result = _try_parse_text(candidate)
                if result is not None:
                    data = result
                    break

        # D. Block [...] lớn nhất
        if data is None:
            m = _re.search(r'\[[\s\S]*\]', raw_full)
            if m:
                data = _try_parse_text(m.group())

        if data is None:
            preview = raw_full[:200].replace("\n", " ")
            return JSONResponse(
                {"error": f"Không parse được JSON từ phản hồi AI. Preview: {preview!r}",
                 "questions": []},
                status_code=500,
            )

        questions = data.get("questions", []) if isinstance(data, dict) else []
        for i, q in enumerate(questions):
            q["question_number"] = i + 1
            q.setdefault("section",    section)
            q.setdefault("has_figure", False)
        return JSONResponse({"questions": questions})
    except Exception as e:
        return JSONResponse({"error": str(e), "questions": []}, status_code=500)


# Phục vụ ảnh đã trích xuất: /images/p1_img1.jpeg
IMAGES_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/images", StaticFiles(directory=str(IMAGES_DIR)), name="images")
app.mount("/class-docs", StaticFiles(directory=str(CLASS_DOCS_DIR)), name="class-docs")
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")

SUBJECT_NAMES = {'toan': 'toán', 'ly': 'vật lí', 'hoa': 'hóa học'}


def _topic_list_for(subject: str, grade: str):
    """(danh sách chủ đề, tên môn) cho phân loại. Mặc định về Toán khi môn lạ.

    Toàn bộ nhãn chủ đề (kể cả nhãn "gốc" trước đây hardcode trong code) sống
    trong bảng custom_topics — seed 1 lần từ topic_seed.json, sau đó giáo viên
    trở lên sửa/xoá/thêm trực tiếp qua /api/topics/custom."""
    name = SUBJECT_NAMES.get(subject, SUBJECT_NAMES['toan'])
    topics = [c["topic"] for c in db.list_custom_topics(subject, grade)]
    return topics, name


_GROQ_CLIENT_CACHE = None

def _get_groq():
    global _GROQ_CLIENT_CACHE
    if _GROQ_CLIENT_CACHE is None:
        keys = load_api_keys()
        _GROQ_CLIENT_CACHE = Groq(api_key=keys[0])
    return _GROQ_CLIENT_CACHE


@app.post("/api/classify-question")
async def classify_question(request: Request):
    """AI phân loại chủ đề + độ khó cho 1 câu hỏi."""
    import random
    body = await request.json()
    text    = (body.get("question_text") or "").strip()[:700]
    grade   = body.get("grade", "thpt")
    subject = body.get("subject", "toan")
    if not text:
        return {"topic_label": None, "level_label": None}

    topic_list, subject_name = _topic_list_for(subject, grade)
    topics_str = "\n".join(f"- {t}" for t in topic_list)
    level_name = "THPT" if grade == "thpt" else "THCS"

    prompt = f"""Phân loại câu hỏi {subject_name} {level_name} sau theo chuẩn 4 mức độ nhận thức của Bộ GD&ĐT Việt Nam:

Câu hỏi: {text}

Danh sách chủ đề hợp lệ:
{topics_str}

Mức độ nhận thức (chọn đúng tên):
- Nhận biết: nhớ công thức, định nghĩa, nhận diện khái niệm
- Thông hiểu: hiểu bản chất, áp dụng trực tiếp công thức
- Vận dụng: kết hợp nhiều kiến thức để giải
- Vận dụng cao: bài toán mới, nhiều bước suy luận, cần tư duy sâu

Trả về JSON ĐÚNG ĐỊNH DẠNG, không giải thích thêm:
{{"topic_label": "<tên chủ đề đúng y chang danh sách>", "level_label": "<Nhận biết|Thông hiểu|Vận dụng|Vận dụng cao>"}}"""

    try:
        groq = _get_groq()
        resp = groq.chat.completions.create(
            model="openai/gpt-oss-20b",  # llama-3.1-8b-instant bị Groq khai tử
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=80,
        )
        raw = resp.choices[0].message.content.strip()
        # strip markdown fences if present
        raw = raw.strip("```json").strip("```").strip()
        data = json.loads(raw)
        return {
            "topic_label": data.get("topic_label") or None,
            "level_label": data.get("level_label") or None,
        }
    except Exception as e:
        return JSONResponse({"topic_label": None, "level_label": None, "error": str(e)}, status_code=200)


@app.get("/api/topics/custom")
async def list_custom_topics(subject: str = None, grade: str = None, caller: dict = Depends(require_teacher)):
    """Toàn bộ nhãn chủ đề cho môn + cấp học (dùng chung toàn hệ thống)."""
    return {"topics": db.list_custom_topics(subject, grade)}


@app.post("/api/topics/custom")
async def add_custom_topic(request: Request, caller: dict = Depends(require_teacher)):
    """Giáo viên trở lên thêm 1 nhãn chủ đề mới cho môn + cấp học."""
    body = await request.json()
    subject = (body.get("subject") or "").strip()
    grade = (body.get("grade") or "").strip()
    topic = (body.get("topic") or "").strip()
    group = (body.get("group") or "").strip()
    if subject not in ("toan", "ly", "hoa") or grade not in ("thpt", "thcs"):
        return JSONResponse({"error": "Môn hoặc cấp học không hợp lệ."}, status_code=400)
    if not topic:
        return JSONResponse({"error": "Tên chủ đề không được để trống."}, status_code=400)
    created = db.add_custom_topic(subject, grade, topic, group, caller["id"])
    return {"ok": True, "topic": created}


@app.put("/api/topics/custom/{topic_id}")
async def update_custom_topic(topic_id: int, request: Request, caller: dict = Depends(require_teacher)):
    """Giáo viên trở lên sửa tên/nhóm 1 nhãn chủ đề (dùng chung, không giới hạn theo người tạo)."""
    body = await request.json()
    topic = body.get("topic")
    group = body.get("group")
    if topic is not None:
        topic = topic.strip()
        if not topic:
            return JSONResponse({"error": "Tên chủ đề không được để trống."}, status_code=400)
    updated = db.update_custom_topic(topic_id, topic=topic, group_name=group)
    if not updated:
        return JSONResponse({"error": "Không tìm thấy nhãn chủ đề."}, status_code=404)
    return {"ok": True, "topic": updated}


@app.delete("/api/topics/custom/{topic_id}")
async def delete_custom_topic(topic_id: int, caller: dict = Depends(require_teacher)):
    """Giáo viên trở lên xoá 1 nhãn chủ đề (dùng chung, không giới hạn theo người tạo)."""
    if not db.delete_custom_topic(topic_id):
        return JSONResponse({"error": "Không tìm thấy nhãn chủ đề."}, status_code=404)
    return {"ok": True}


@app.get("/api/questions/bank")
async def get_questions_bank(
    topic: str   = None,
    level: str   = None,
    subject: str = None,
    limit: int   = 10,
):
    """Lấy ngẫu nhiên câu hỏi từ ngân hàng (toàn bộ exams đã lưu) theo nhãn.
    Lọc theo môn nếu có (đề cũ chưa gắn môn được coi là Toán)."""
    import random as _random
    data = db.load_exams()
    pool = []
    for exam in data.values():
        if subject and (exam.get("subject") or "toan") != subject:
            continue
        exam_title = exam.get("title", "")
        for sec_name, sec_data in (exam.get("sections") or {}).items():
            for q in (sec_data.get("questions") or []):
                if topic and q.get("topic_label") != topic:
                    continue
                if level and q.get("level_label") != level:
                    continue
                pool.append({
                    **q,
                    "_exam_id":    exam.get("id", ""),
                    "_exam_title": exam_title,
                    "_section":    sec_name,
                })
    _random.shuffle(pool)
    return {"questions": pool[:limit], "total_available": len(pool)}


# Phục vụ frontend SPA (production build)
if FRONTEND_DIST.exists():
    @app.get("/")
    async def serve_root():
        return FileResponse(str(FRONTEND_DIST / "index.html"))

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        """Trả về file tĩnh nếu tồn tại, ngược lại trả về index.html (SPA routing)."""
        candidate = FRONTEND_DIST / full_path
        if candidate.exists() and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
