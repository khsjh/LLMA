from __future__ import annotations

import re


QWEN_STOP_TOKENS = [
    "<|endoftext|>",
    "<|im_start|>user",
    "<|im_start|>assistant",
    "<|im_start|>system",
    "<|im_start|>",
    "<|im_end|>",
]

LEAKED_TURN_MARKERS = [
    "\nuser\n",
    "\nassistant\n",
    "\nsystem\n",
]

FINAL_MARKERS = [
    "최종 답변:",
    "최종답변:",
    "Final Answer:",
    "final answer:",
]

THINK_BLOCK_RE = re.compile(r"(?is)<think>.*?</think>\s*")

PLANNING_LEAK_TERMS = [
    "understanding the requirements",
    "drafting the content",
    "drafting content",
    "constructing the output",
    "refining the mermaid",
    "refining the table",
    "refining the text",
    "mermaid design",
    "table content",
    "review against constraints",
    "check constraints",
    "final polish",
    "local search returned no results",
    "검색된 로컬 근거 문서가 없습니다",
    "this is simple and clear",
]

PLANNING_LINE_RE = re.compile(
    r"(?is)^\s*(?:[-*]\s*)?(?:\*+\s*)?"
    r"(?:understanding the requirements|drafting the content|drafting content|"
    r"constructing the output|refining the mermaid|refining the table|"
    r"refining the text|mermaid design|table content|review against constraints|"
    r"check constraints|final polish|wait,? checking|wait,? check constraint)"
)


def strip_stop_tokens(text: str) -> str:
    cleaned = text or ""

    for marker in QWEN_STOP_TOKENS:
        if marker in cleaned:
            cleaned = cleaned.split(marker, 1)[0]

    for marker in LEAKED_TURN_MARKERS:
        if marker in cleaned:
            cleaned = cleaned.split(marker, 1)[0]

    return cleaned.strip()


def strip_thinking(text: str) -> str:
    cleaned = text or ""

    cleaned = THINK_BLOCK_RE.sub("", cleaned)

    if "</think>" in cleaned:
        cleaned = cleaned.rsplit("</think>", 1)[-1]

    if "<think>" in cleaned:
        cleaned = cleaned.split("<think>", 1)[0]

    return cleaned.replace("<think>", "").replace("</think>", "").strip()


def keep_after_final_marker(text: str) -> str:
    cleaned = text or ""

    for marker in FINAL_MARKERS:
        if marker in cleaned:
            return cleaned.rsplit(marker, 1)[-1].strip()

    return cleaned.strip()


def drop_planning_lines(text: str) -> str:
    kept_lines: list[str] = []

    for line in (text or "").splitlines():
        stripped = line.strip()

        if not stripped:
            kept_lines.append(line)
            continue

        lower = stripped.lower()

        if PLANNING_LINE_RE.search(stripped):
            continue

        if "-> ok" in lower and (
            "constraint" in lower
            or "출력" in lower
            or "답변" in lower
            or "mermaid" in lower
        ):
            continue

        if lower.startswith(("i will ", "let's ", "need to ", "ensure ")):
            continue

        kept_lines.append(line)

    return "\n".join(kept_lines).strip()


def sanitize_model_answer(text: str, remove_thinking: bool = True) -> str:
    cleaned = strip_stop_tokens(text or "")

    if remove_thinking:
        cleaned = strip_thinking(cleaned)

    cleaned = keep_after_final_marker(cleaned)
    cleaned = drop_planning_lines(cleaned)

    return cleaned.strip()


def looks_like_planning_leak(text: str) -> bool:
    cleaned = text or ""

    if not cleaned.strip():
        return False

    lower = cleaned.lower()

    hits = sum(term in lower for term in PLANNING_LEAK_TERMS)

    if hits >= 2:
        return True

    if "review against constraints" in lower:
        return True

    if "-> ok" in lower and (
        "constraint" in lower
        or "출력" in lower
        or "mermaid" in lower
    ):
        return True

    if re.search(
        r"(?is)\*\s+\*\*(input|context|mermaid design|table content|review)",
        cleaned,
    ):
        return True

    return False


def needs_retry_answer(text: str) -> bool:
    cleaned = text or ""

    if not cleaned.strip():
        return True

    if re.fullmatch(r"[\s`]*", cleaned):
        return True

    return looks_like_planning_leak(cleaned)
