"""Shared helpers for reliable Gemini REST API interactions.

Centralizes transient-error classification, bounded exponential backoff with
jitter (`Retry-After`-aware), response candidate extraction (skipping Gemini
2.5 `thought` parts and rejecting blocked/truncated `finishReason` values),
and strict JSON object parsing.
"""

from __future__ import annotations

import json
import random
import re
from typing import Any

import httpx

RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
FATAL_AUTH_STATUS_CODES: frozenset[int] = frozenset({401, 403})
TRANSIENT_HTTP_ERRORS: tuple[type[Exception], ...] = (
    httpx.TimeoutException,
    httpx.ConnectError,
    httpx.NetworkError,
    httpx.ReadError,
    httpx.RemoteProtocolError,
)
BLOCKED_FINISH_REASONS: frozenset[str] = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
        "MALFORMED_FUNCTION_CALL",
        "MAX_TOKENS",
    }
)

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def compute_retry_delay_seconds(
    attempt: int,
    response: httpx.Response | None = None,
    *,
    base_delay: float = 1.0,
    max_delay: float = 15.0,
    jitter: bool = True,
) -> float:
    """Compute bounded exponential backoff with optional jitter.

    When the upstream server returns a valid numeric `Retry-After` header,
    that duration is honored (clamped to `[0.1, max_delay]`) without reducing
    it via jitter.
    """
    exp_delay = min(max_delay, base_delay * (2 ** max(0, attempt - 1)))

    if response is not None and hasattr(response, "headers") and response.headers:
        retry_after = response.headers.get("retry-after") or response.headers.get("Retry-After")
        if retry_after:
            try:
                parsed = float(str(retry_after).strip())
                if parsed > 0:
                    return min(max_delay, max(0.1, max(exp_delay, parsed)))
            except (TypeError, ValueError):
                pass

    if jitter:
        return round(min(max_delay, max(0.05, exp_delay * random.uniform(0.8, 1.2))), 3)
    return round(exp_delay, 3)


def extract_gemini_text(body: Any) -> str:
    """Extract concatenated non-thought candidate text from a Gemini response.

    Raises `ValueError` when the prompt was blocked, candidates are missing,
    generation ended with an incomplete/blocked `finishReason`, or no text
    parts were returned.
    """
    if not isinstance(body, dict):
        raise ValueError(f"Expected dict response from Gemini, got {type(body).__name__}")

    prompt_feedback = body.get("promptFeedback")
    if isinstance(prompt_feedback, dict):
        block_reason = prompt_feedback.get("blockReason")
        if block_reason:
            raise ValueError(f"Gemini prompt blocked (blockReason={block_reason})")

    candidates = body.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("No candidates in Gemini response")

    first_candidate = candidates[0]
    if not isinstance(first_candidate, dict):
        raise ValueError("First Gemini candidate is not an object")

    finish_reason = first_candidate.get("finishReason")
    if isinstance(finish_reason, str) and finish_reason.upper() in BLOCKED_FINISH_REASONS:
        raise ValueError(f"Gemini generation incomplete (finishReason={finish_reason})")

    content = first_candidate.get("content")
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list) or not parts:
        raise ValueError("No content parts in Gemini candidate")

    text_chunks: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        # Gemini 2.5 Flash can include internal reasoning parts flagged `thought: true`.
        if part.get("thought") is True:
            continue
        part_text = part.get("text")
        if isinstance(part_text, str) and part_text.strip():
            text_chunks.append(part_text)

    combined = "\n".join(text_chunks).strip()
    if not combined:
        raise ValueError("No text content in Gemini candidate")
    return combined


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from Gemini output, stripping optional code fences."""
    cleaned = raw_text.strip()
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            parsed = json.loads(cleaned[start : end + 1])
        else:
            raise

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object from Gemini, got {type(parsed).__name__}")
    return parsed
