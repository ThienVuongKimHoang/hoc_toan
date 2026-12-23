"""
Vocab practice AI ("Ôn luyện IELTS" — thử nghiệm riêng tư 1 tài khoản):
sinh câu ví dụ qua Groq. Logic thuần (prompt/parse), được port từ
hoc_tap/backend/vocab.py — không tự tạo Groq client ở đây, client đã xoay
vòng key được truyền vào từ api.py (theo cách ielts_grading.run_grading
nhận client làm tham số thay vì tự khởi tạo).
"""
from __future__ import annotations

import json
import re

TEXT_MODEL = "openai/gpt-oss-20b"  # llama-3.1-8b-instant bị Groq khai tử

EXAMPLES_PROMPT = """Create 3 example sentences using the English word "{word}" (Vietnamese: {vietnamese}).
Return this exact JSON structure:
{{
  "examples": [
    {{"english": "sentence 1", "vietnamese": "bản dịch 1"}},
    {{"english": "sentence 2", "vietnamese": "bản dịch 2"}},
    {{"english": "sentence 3", "vietnamese": "bản dịch 3"}}
  ]
}}
Use B1-B2 level English. Make sentences natural and memorable."""


def parse_llm_json(raw: str) -> dict:
    """Bỏ code-fence markdown rồi parse JSON. Ném ValueError nếu hỏng (route bọc lại thành 502)."""
    cleaned = re.sub(r"^```(?:json)?\s*", "", (raw or "").strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise ValueError("Không thể phân tích phản hồi từ AI.") from e


# ─── Bài luyện "Đặt câu với từ" — AI chấm câu học sinh tự đặt ────────────────

CHECK_SENTENCE_PROMPT = """A Vietnamese IELTS learner is practising the target word/phrase below by writing their own sentence.

Target: "{word}" ({pos}) — Vietnamese meaning: {meaning}
Student sentence: {sentence}
{context}
Evaluate. Rules:
- "usedTarget": true if the sentence contains the target (any correct inflection/word-family form counts).
- "usedCorrectly": true if the target is used with the right meaning, grammar and collocation.
- "score": 0-10 for the whole sentence (target usage weighs most; 9-10 = natural, accurate and in the right register).
- "errors": ONLY real mistakes (grammar, wrong word/collocation, spelling, wrong meaning of the target). Empty if none. Do NOT invent errors for correct wording.
  - "error": exact substring copied character-by-character from the student sentence (1-8 words)
  - "fix": the correction, "type": "grammar" | "vocab" | "coherence" | "task", "explain": VIETNAMESE explanation of why.
- "corrected": the student sentence with only the errors fixed.
- "better": a natural IELTS-style (band 7.5+) sentence with the same idea that uses the target well (spoken style for a Speaking phrase).
- "feedback": 1-2 sentences in VIETNAMESE about how the target was used.
- "collocationTip": 1 sentence in VIETNAMESE with useful collocations/patterns for the target.

Return ONLY JSON:
{{"usedTarget": true, "usedCorrectly": true, "score": 7, "errors": [{{"error": "...", "fix": "...", "type": "grammar", "explain": "..."}}], "corrected": "...", "better": "...", "feedback": "...", "collocationTip": "..."}}"""


SKILL_CONTEXT = {
    "speaking": "Context: this is a phrase for IELTS SPEAKING. Judge the sentence as natural spoken English: "
                "informal but appropriate wording is correct, do NOT mark it as an error for being conversational.\n",
    "writing": "Context: this is a phrase for IELTS WRITING (academic). Informal or spoken wording in the rest "
               "of the sentence is a register problem to mention in the feedback.\n",
}


def check_sentence(llm, word: str, pos: str, meaning: str, sentence: str, skill: str = "") -> dict:
    """llm: writing_practice.LLM (GPU, lỗi thì Groq). Trả về kết quả đã chuẩn hoá."""
    import ielts_grading as ielts  # import muộn: module này vốn chỉ chứa prompt/parse thuần

    data = llm.json([
        {"role": "system", "content": "You are an IELTS vocabulary tutor. Return ONLY valid JSON."},
        {"role": "user", "content": CHECK_SENTENCE_PROMPT.format(
            word=word, pos=pos or "?", meaning=meaning or "?", sentence=sentence,
            context=SKILL_CONTEXT.get(skill, ""))},
    ], temperature=0.2, max_tokens=1200)
    try:
        score = max(0, min(10, round(float(data.get("score")))))
    except (TypeError, ValueError):
        score = 0
    errors = ielts.locate_corrections(sentence, [
        {"error": str(e.get("error") or ""), "fix": str(e.get("fix") or ""),
         "explain": str(e.get("explain") or ""), "type": str(e.get("type") or "")}
        for e in (data.get("errors") or []) if isinstance(e, dict) and e.get("error")
    ])
    return {
        "usedTarget": bool(data.get("usedTarget")),
        "usedCorrectly": bool(data.get("usedCorrectly")),
        "score": score,
        "errors": errors,
        "corrected": str(data.get("corrected") or ""),
        "better": str(data.get("better") or ""),
        "feedback": str(data.get("feedback") or ""),
        "collocationTip": str(data.get("collocationTip") or ""),
        "model": llm.last_model,
    }


# ─── Tra nghĩa từ/cụm người dùng bôi đen khi đọc/viết (để lưu vào kho từ) ────────

LOOKUP_PROMPT = """A Vietnamese IELTS learner highlighted this text while reading: "{text}"
Context sentence: {context}

Give a learner's dictionary entry for the highlighted item AS USED IN THIS CONTEXT.
- "word": the dictionary form (lemma). Inflected word → base form ("exacerbated" → "exacerbate", "studies" → "study"). Keep multi-word expressions/collocations as a phrase in base form. Fix capitalisation (lowercase unless a proper noun).
- "pos": part of speech abbreviation (n., v., adj., adv., phr., …)
- "vietnamese": concise Vietnamese meaning that fits this context (max ~12 words)
- "ipa": IPA transcription of "word" (American), without slashes
- "example": the context sentence if it is a good example, otherwise a short natural academic sentence using the word
- "collocations": 2-4 common collocations
- "family": 0-4 other word-family members
- "level": CEFR level: A2, B1, B2, C1 or C2
- "note": 1 short VIETNAMESE note on usage in this context (or "")

Return ONLY JSON: {{"word": "...", "pos": "...", "vietnamese": "...", "ipa": "...", "example": "...", "collocations": ["..."], "family": ["..."], "level": "B2", "note": "..."}}"""


def lookup_word(llm, text: str, context: str) -> dict:
    data = llm.json([
        {"role": "system", "content": "You are an English-Vietnamese learner's dictionary. Return ONLY valid JSON."},
        {"role": "user", "content": LOOKUP_PROMPT.format(text=text, context=context or "(none)")},
    ], temperature=0.0, max_tokens=600)
    word = re.sub(r"\s+", " ", str(data.get("word") or text)).strip()[:60]
    return {
        "word": word,
        "pos": str(data.get("pos") or "").strip()[:20],
        "vietnamese": re.sub(r"\s+", " ", str(data.get("vietnamese") or "")).strip()[:200],
        "ipa": str(data.get("ipa") or "").strip().strip("/")[:80],
        "example": re.sub(r"\s+", " ", str(data.get("example") or context or "")).strip()[:400],
        "collocations": [str(c).strip() for c in (data.get("collocations") or []) if str(c).strip()][:4],
        "family": [str(c).strip() for c in (data.get("family") or []) if str(c).strip()][:4],
        "level": data.get("level") if data.get("level") in ("A2", "B1", "B2", "C1", "C2") else "B2",
        "note": str(data.get("note") or "").strip()[:300],
        "model": llm.last_model,
    }
