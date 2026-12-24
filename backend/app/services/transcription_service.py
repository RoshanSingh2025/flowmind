"""Speech-to-text service.

Defines `TranscriptionService` as the interface the rest of the app depends
on, and `FasterWhisperTranscriptionService` as the current (local, free)
implementation. Swapping to a different provider (e.g. a hosted API) means
writing a new class that satisfies the same interface — nothing else in the
app changes.
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_NON_LATIN_ALPHA_RE = re.compile(r"[^\x00-\u024F\d\s\W_]", re.UNICODE)
_ALPHA_CHAR_RE = re.compile(r"[^\W\d_]", re.UNICODE)
_NON_LATIN_WORD_RE = re.compile(r"\S*[^\x00-\u024F\d\s\W_]{2,}\S*", re.UNICODE)


class TranscriptionError(Exception):
    """Raised when speech-to-text fails for any reason."""


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    """A single segment from Whisper transcription with accurate timestamps."""

    text: str
    start: float
    end: float
    confidence: float = 1.0


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """Complete transcription result with full text and individual segments."""

    text: str
    segments: tuple[TranscriptSegment, ...]
    language: str | None = None
    language_probability: float | None = None

    @property
    def duration(self) -> float:
        """Total duration covered by segments."""
        if not self.segments:
            return 0.0
        return max(seg.end for seg in self.segments)


class TranscriptionService(Protocol):
    async def transcribe(self, audio_path: Path) -> TranscriptionResult:
        """Return the full transcript text and segments for the audio file at `audio_path`."""
        ...


class FasterWhisperTranscriptionService:
    """Local, offline speech-to-text using faster-whisper (CTranslate2-based
    Whisper). No API key, no per-request cost — the tradeoff is CPU time and
    a one-time model download on first use.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model = None  # lazy-loaded: avoids paying model-load cost at import time

    def _get_model(self):
        if self._model is None:
            # Imported lazily so the (large) faster-whisper/ctranslate2
            # dependency is only touched by code paths that actually
            # transcribe, keeping app startup fast for everything else.
            from faster_whisper import WhisperModel

            logger.info(
                "whisper_model_loading",
                model_size=self._settings.whisper_model_size,
                device=self._settings.whisper_device,
            )
            self._model = WhisperModel(
                self._settings.whisper_model_size,
                device=self._settings.whisper_device,
                compute_type=self._settings.whisper_compute_type,
            )
        return self._model

    async def transcribe(self, audio_path: Path) -> TranscriptionResult:
        if not audio_path.exists():
            raise TranscriptionError(f"Audio file not found: {audio_path}")

        try:
            import asyncio

            # faster-whisper's API is synchronous/CPU-bound; run it in a
            # worker thread so it doesn't block the event loop.
            return await asyncio.to_thread(self._transcribe_sync, audio_path)
        except TranscriptionError:
            raise
        except Exception as exc:  # noqa: BLE001 - wrap any whisper/ctranslate2 failure
            raise TranscriptionError(f"Transcription failed: {exc}") from exc

    def _transcribe_sync(self, audio_path: Path) -> TranscriptionResult:
        model = self._get_model()
        kwargs = self._build_transcribe_kwargs(model)

        try:
            segments, info = model.transcribe(str(audio_path), **kwargs)
        except Exception as exc:
            if kwargs.get("vad_filter"):
                logger.warning(
                    "whisper_vad_fallback",
                    error=str(exc),
                )
                fallback_kwargs = {k: v for k, v in kwargs.items() if k != "vad_filter"}
                if "vad_filter" in kwargs:
                    fallback_kwargs["vad_filter"] = False
                segments, info = model.transcribe(str(audio_path), **fallback_kwargs)
            else:
                raise

        detected_language = getattr(info, "language", None) or None
        raw_prob = getattr(info, "language_probability", None)
        language_prob = float(raw_prob) if raw_prob is not None else None

        transcript_segments = self._normalize_segments(
            list(segments),
            detected_language=detected_language,
            language_probability=language_prob,
        )

        full_text = " ".join(seg.text for seg in transcript_segments).strip()
        if not full_text:
            raise TranscriptionError("Transcription produced no text (silent or unsupported audio)")

        return TranscriptionResult(
            text=full_text,
            segments=tuple(transcript_segments),
            language=detected_language,
            language_probability=language_prob,
        )

    def _build_transcribe_kwargs(self, model: Any) -> dict[str, Any]:
        """Build supported Whisper decoding options compatible with test mocks."""
        candidates: dict[str, Any] = {
            "vad_filter": getattr(self._settings, "whisper_vad_filter", True),
            "condition_on_previous_text": getattr(
                self._settings, "whisper_condition_on_previous_text", False
            ),
            "compression_ratio_threshold": getattr(
                self._settings, "whisper_compression_ratio_threshold", 2.4
            ),
            "no_speech_threshold": getattr(self._settings, "whisper_no_speech_threshold", 0.6),
        }
        explicit_language = getattr(self._settings, "whisper_language", None)
        if explicit_language:
            candidates["language"] = explicit_language
        initial_prompt = getattr(self._settings, "whisper_initial_prompt", None)
        if initial_prompt and str(initial_prompt).strip():
            candidates["initial_prompt"] = str(initial_prompt).strip()
        candidates["word_timestamps"] = True

        try:
            sig = inspect.signature(model.transcribe)
        except (TypeError, ValueError):
            return {}

        accepts_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if accepts_var_kw:
            return candidates
        return {k: v for k, v in candidates.items() if k in sig.parameters}

    def _normalize_segments(
        self,
        raw_segments: list[Any],
        *,
        detected_language: str | None,
        language_probability: float | None,
    ) -> list[TranscriptSegment]:
        """Filter hallucinations/loops and normalize timestamps without inventing text."""
        enforce_latin_script = (
            detected_language is not None
            and detected_language.lower().startswith("en")
            and (language_probability is None or language_probability >= 0.7)
        )

        cleaned: list[TranscriptSegment] = []
        prev_norm_text: str | None = None
        prev_end = 0.0

        for segment in raw_segments:
            text = " ".join((getattr(segment, "text", "") or "").strip().split())
            if not text:
                continue

            avg_logprob = getattr(segment, "avg_logprob", None)
            confidence = (
                round(min(1.0, max(0.0, 1.0 + avg_logprob)), 2) if avg_logprob is not None else 1.0
            )
            no_speech_prob = getattr(segment, "no_speech_prob", None)
            compression_ratio = getattr(segment, "compression_ratio", None)

            # Drop high-probability silence hallucinations with weak acoustic confidence
            if no_speech_prob is not None and no_speech_prob > 0.85 and confidence < 0.6:
                logger.debug(
                    "whisper_dropped_silence_segment",
                    no_speech_prob=no_speech_prob,
                    confidence=confidence,
                )
                continue

            # Drop decoding-loop hallucinations (high compression ratio or repeated short n-grams)
            if self._is_repetition_hallucination(text, compression_ratio):
                logger.debug(
                    "whisper_dropped_repetition_loop",
                    compression_ratio=compression_ratio,
                    text_preview=text[:80],
                )
                continue

            # Keep English transcript clean of isolated foreign-script hallucination artifacts
            if enforce_latin_script:
                ratio = self._non_latin_alpha_ratio(text)
                if ratio > 0.5:
                    logger.debug(
                        "whisper_dropped_foreign_script_hallucination",
                        non_latin_ratio=round(ratio, 2),
                        detected_language=detected_language,
                    )
                    continue
                if ratio > 0.0:
                    text = self._strip_non_latin_tokens(text)
                    if not text:
                        continue

            raw_start = max(0.0, float(getattr(segment, "start", 0.0)))
            raw_end = max(raw_start, float(getattr(segment, "end", raw_start)))
            # Drop tiny very-low-confidence clipped suffix artifacts (e.g. "log." after "dialog.")
            # without ever dropping real short words like "Save." or "Done." at video end.
            if (
                confidence < 0.1
                and len(text.split()) == 1
                and (raw_end - raw_start) < 0.5
                and cleaned
                and self._is_clipped_tail_suffix(cleaned[-1].text, text)
            ):
                logger.debug(
                    "whisper_dropped_tail_artifact",
                    confidence=confidence,
                    text=text,
                )
                continue
            # Fix slight overlapping boundaries while keeping monotonic timelines
            start = round(
                max(
                    (
                        prev_end
                        if raw_start < prev_end and (prev_end - raw_start) <= 0.5
                        else raw_start
                    ),
                    0.0,
                ),
                2,
            )
            end = round(max(start, raw_end), 2)

            norm_text = re.sub(r"[^\w\s]", "", text.lower()).strip()
            # Collapse immediate adjacent loop repeats emitted across Whisper chunk boundaries
            if norm_text and norm_text == prev_norm_text and (start - prev_end) <= 1.5:
                logger.debug(
                    "whisper_collapsed_adjacent_repeat",
                    start=start,
                    text_preview=text[:60],
                )
                prev_end = max(prev_end, end)
                continue

            raw_words = getattr(segment, "words", None)
            split_segments = self._split_multi_sentence_segment(
                text=text,
                start=start,
                end=end,
                confidence=confidence,
                words=raw_words,
            )
            cleaned.extend(split_segments)
            prev_norm_text = norm_text
            prev_end = end

        return cleaned

    @staticmethod
    def _non_latin_alpha_ratio(text: str) -> float:
        alpha_chars = _ALPHA_CHAR_RE.findall(text)
        if not alpha_chars:
            return 0.0
        non_latin = _NON_LATIN_ALPHA_RE.findall(text)
        return len(non_latin) / len(alpha_chars)

    @staticmethod
    def _strip_non_latin_tokens(text: str) -> str:
        cleaned = _NON_LATIN_WORD_RE.sub("", text)
        return " ".join(cleaned.split()).strip(" ,;:-")

    @staticmethod
    def _is_clipped_tail_suffix(previous_text: str, candidate_text: str) -> bool:
        """Return True only when `candidate_text` is a strict trailing syllable/suffix
        of the final word in `previous_text` (e.g. 'log' after 'dialog')."""
        prev_words = re.findall(r"[a-z]+", previous_text.lower())
        cand_words = re.findall(r"[a-z]+", candidate_text.lower())
        if not prev_words or len(cand_words) != 1:
            return False
        prev_last = prev_words[-1]
        cand = cand_words[0]
        return 1 <= len(cand) < len(prev_last) and prev_last.endswith(cand)

    @staticmethod
    def _split_multi_sentence_segment(
        *,
        text: str,
        start: float,
        end: float,
        confidence: float,
        words: Any = None,
    ) -> list[TranscriptSegment]:
        """Split a long Whisper segment on sentence punctuation or acoustic pauses
        so downstream multimodal reasoning aligns one step per spoken action even
        when `initial_prompt` emits one long segment or speech lacks punctuation."""
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]

        # Prefer exact acoustic word timestamps (split on punctuation OR >= 0.7s pause).
        if words:
            word_list = [w for w in words if (getattr(w, "word", "") or "").strip()]
            if word_list:
                grouped: list[TranscriptSegment] = []
                buf_tokens: list[str] = []
                buf_start: float | None = None
                buf_end: float = start
                for word_obj in word_list:
                    token = (getattr(word_obj, "word", "") or "").strip()
                    w_start = max(start, float(getattr(word_obj, "start", buf_end)))
                    w_end = max(w_start, float(getattr(word_obj, "end", w_start)))
                    # Split on a natural speech pause even when punctuation is absent.
                    if buf_tokens and buf_start is not None and (w_start - buf_end) >= 0.7:
                        sent_text = " ".join(buf_tokens).strip()
                        if sent_text:
                            grouped.append(
                                TranscriptSegment(
                                    text=sent_text,
                                    start=round(buf_start, 2),
                                    end=round(max(buf_start, buf_end), 2),
                                    confidence=confidence,
                                )
                            )
                        buf_tokens = []
                        buf_start = None
                    if buf_start is None:
                        buf_start = w_start
                    buf_tokens.append(token)
                    buf_end = min(end, w_end) if end > start else w_end
                    if token.endswith((".", "!", "?")):
                        sent_text = " ".join(buf_tokens).strip()
                        if sent_text:
                            grouped.append(
                                TranscriptSegment(
                                    text=sent_text,
                                    start=round(buf_start, 2),
                                    end=round(max(buf_start, buf_end), 2),
                                    confidence=confidence,
                                )
                            )
                        buf_tokens = []
                        buf_start = None
                if buf_tokens and buf_start is not None:
                    grouped.append(
                        TranscriptSegment(
                            text=" ".join(buf_tokens).strip(),
                            start=round(buf_start, 2),
                            end=round(max(buf_start, end), 2),
                            confidence=confidence,
                        )
                    )
                if len(grouped) > 1:
                    return grouped

        if len(sentences) <= 1:
            # Fallback for long unpunctuated segments without word timestamps.
            span = max(0.0, end - start)
            tokens = text.split()
            if span > 10.0 and len(tokens) >= 10:
                chunk_count = max(2, round(span / 6.0))
                chunk_size = max(1, (len(tokens) + chunk_count - 1) // chunk_count)
                chunks = [
                    " ".join(tokens[i : i + chunk_size]) for i in range(0, len(tokens), chunk_size)
                ]
                total_chars = sum(len(c) for c in chunks) or 1
                cursor = start
                chunked: list[TranscriptSegment] = []
                for idx, chunk in enumerate(chunks):
                    is_last = idx == len(chunks) - 1
                    next_end = (
                        end if is_last else round(cursor + span * (len(chunk) / total_chars), 2)
                    )
                    chunked.append(
                        TranscriptSegment(
                            text=chunk,
                            start=round(cursor, 2),
                            end=round(max(cursor, next_end), 2),
                            confidence=confidence,
                        )
                    )
                    cursor = max(cursor, next_end)
                return chunked
            return [TranscriptSegment(text=text, start=start, end=end, confidence=confidence)]

        # Fallback: proportional split by character length across [start, end].
        total_chars = sum(len(s) for s in sentences) or 1
        span = max(0.0, end - start)
        cursor = start
        result: list[TranscriptSegment] = []
        for idx, sent in enumerate(sentences):
            is_last = idx == len(sentences) - 1
            next_end = end if is_last else round(cursor + span * (len(sent) / total_chars), 2)
            result.append(
                TranscriptSegment(
                    text=sent,
                    start=round(cursor, 2),
                    end=round(max(cursor, next_end), 2),
                    confidence=confidence,
                )
            )
            cursor = max(cursor, next_end)
        return result

    @staticmethod
    def _is_repetition_hallucination(text: str, compression_ratio: float | None) -> bool:
        words = re.findall(r"\w+", text.lower())
        if len(words) >= 8:
            # Same 1-4 word phrase repeated consecutively >= 4 times
            for n in (1, 2, 3, 4):
                for i in range(len(words) - n * 4 + 1):
                    gram = words[i : i + n]
                    if all(words[i + k * n : i + (k + 1) * n] == gram for k in range(1, 4)):
                        return True
        return (
            compression_ratio is not None
            and compression_ratio > 2.4
            and len(set(words)) <= max(2, len(words) // 4)
        )
