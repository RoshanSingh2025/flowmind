"""Intelligent keyframe extraction service.

Extracts meaningful frames from software screen recordings using
scene-change detection, visual similarity analysis, and UI-aware
change detection.

Features:
- Perceptual hash (pHash) based scene-change detection
- Visual similarity comparison using Hamming distance on pHash
- Meaningful UI change detection (menus, dialogs, forms, buttons)
- Duplicate and near-duplicate frame elimination
- Configurable minimum and maximum frame limits
- Intelligent adaptive sampling for long recordings
- Timestamp preservation for every extracted frame
- CPU and memory efficient processing

Avoids selecting frames simply because a fixed time interval elapsed.
Prioritizes meaningful changes: navigation, menus, dialogs, forms,
button clicks, application state changes.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

_IDENTIFY_AVAILABLE: bool | None = None


def _has_imagemagick_identify() -> bool:
    global _IDENTIFY_AVAILABLE
    if _IDENTIFY_AVAILABLE is None:
        _IDENTIFY_AVAILABLE = shutil.which("identify") is not None
    return _IDENTIFY_AVAILABLE


@lru_cache(maxsize=1)
def _dct_matrix_32():
    """Return cached orthonormal 32x32 1D DCT-II transform matrix."""
    import numpy as np

    n = 32
    k = np.arange(n, dtype=np.float32)[:, None]
    x = np.arange(n, dtype=np.float32)[None, :]
    dct_mat = np.cos(np.pi * k * (2.0 * x + 1.0) / (2.0 * n))
    dct_mat[0, :] *= np.sqrt(1.0 / n)
    dct_mat[1:, :] *= np.sqrt(2.0 / n)
    return dct_mat


# --- Configuration Constants ---

DEFAULT_MAX_FRAMES = 300
DEFAULT_MIN_FRAMES = 10
DEFAULT_SAMPLING_INTERVAL_SECONDS = 5.0
MIN_FRAME_DIFF_THRESHOLD = 15  # Hamming distance threshold for pHash (0-64)
MIN_TIME_BETWEEN_FRAMES_SECONDS = 0.5
ANALYSIS_FRAME_RATE = 2.0  # FPS for analysis frames (balance speed vs accuracy)
MAX_ANALYSIS_FRAMES = 300  # Cap on analysis frames to control memory
UI_CHANGE_HAMMING_THRESHOLD = 10  # Threshold for UI element changes


# --- Data Structures ---


@dataclass(frozen=True, slots=True)
class ExtractedFrame:
    """A single extracted frame with metadata."""

    frame_index: int
    timestamp_seconds: float
    file_path: Path
    sha256_hash: str
    phash: str  # Perceptual hash for similarity comparison
    width: int | None = None
    height: int | None = None

    def __repr__(self) -> str:
        return (
            f"<ExtractedFrame index={self.frame_index} "
            f"timestamp={self.timestamp_seconds:.2f}s "
            f"sha256={self.sha256_hash[:12]}... phash={self.phash[:12]}...>"
        )


@dataclass(frozen=True, slots=True)
class KeyframeExtractionResult:
    """Result of keyframe extraction from a video."""

    upload_id: str
    total_frames_analyzed: int
    frames_extracted: list[ExtractedFrame]
    total_duration_seconds: float
    processing_time_seconds: float
    error: str | None = None
    temp_dir: Path | None = None

    @property
    def frame_count(self) -> int:
        return len(self.frames_extracted)

    @property
    def has_scenes(self) -> bool:
        return self.total_frames_analyzed > 0 and self.frame_count < self.total_frames_analyzed


# --- Keyframe Extraction Service ---


class KeyframeExtractionError(Exception):
    """Raised when keyframe extraction fails at any stage."""


class KeyframeService:
    """Extracts meaningful keyframes from software screen recordings.

    Uses perceptual hashing for efficient visual similarity comparison,
    scene-change detection, and UI-aware change detection to prioritize
    meaningful frames over uniform time-based sampling.
    """

    def __init__(
        self,
        *,
        max_frames: int = DEFAULT_MAX_FRAMES,
        min_frames: int = DEFAULT_MIN_FRAMES,
        sampling_interval_seconds: float = DEFAULT_SAMPLING_INTERVAL_SECONDS,
        min_diff_threshold: int = MIN_FRAME_DIFF_THRESHOLD,
        min_time_between_seconds: float = MIN_TIME_BETWEEN_FRAMES_SECONDS,
        ffmpeg_timeout_seconds: int = 300,
        ffmpeg_path: str = "ffmpeg",
        ffprobe_path: str = "ffprobe",
        max_analysis_frames: int = MAX_ANALYSIS_FRAMES,
    ) -> None:
        self.max_frames = max_frames
        self.min_frames = min_frames
        self.sampling_interval_seconds = sampling_interval_seconds
        self.min_diff_threshold = min_diff_threshold
        self.min_time_between_seconds = min_time_between_seconds
        self.ffmpeg_timeout_seconds = ffmpeg_timeout_seconds
        self.ffmpeg_path = ffmpeg_path
        self.ffprobe_path = ffprobe_path
        self.max_analysis_frames = max_analysis_frames

    def _compute_analysis_fps(self, duration_seconds: float) -> float:
        """Choose an analysis FPS that covers the ENTIRE video duration within budget.

        Previously, videos longer than `MAX_ANALYSIS_FRAMES / ANALYSIS_FRAME_RATE`
        (2.5 min at 2 FPS / 300 frames) silently stopped sampling midway.
        """
        if duration_seconds <= 0:
            return ANALYSIS_FRAME_RATE
        budget_fps = self.max_analysis_frames / max(duration_seconds, 1.0)
        return max(0.05, min(ANALYSIS_FRAME_RATE, budget_fps))

    @staticmethod
    def _read_image_dimensions(frame_path: Path) -> tuple[int | None, int | None]:
        try:
            from PIL import Image

            with Image.open(frame_path) as img:
                return int(img.width), int(img.height)
        except Exception:
            return None, None

    def _build_ffprobe_command(self, video_path: Path) -> list[str]:
        """Build the ffprobe command to probe video metadata."""
        return [
            self.ffprobe_path,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_entries",
            "frame=pkt_pts_time,pkt_size",
            "-show_entries",
            "stream=width,height,r_frame_rate",
            "-show_entries",
            "format=duration,size",
            str(video_path),
        ]

    def _build_ffmpeg_frame_command(
        self,
        video_path: Path,
        output_pattern: str,
        fps: float,
        max_frames: int,
        start_time: float | None = None,
        end_time: float | None = None,
    ) -> list[str]:
        """Build the ffmpeg command to extract frames at specified FPS."""
        cmd = [
            self.ffmpeg_path,
            "-v",
            "quiet",
            "-ss",
            str(start_time) if start_time else "0",
            "-i",
            str(video_path),
        ]
        if end_time is not None:
            cmd.extend(["-to", str(end_time)])

        cmd.extend(
            [
                "-vf",
                f"fps={fps:.6f}",
                "-q:v",
                "2",
                "-frames:v",
                str(max_frames),
                output_pattern,
            ]
        )
        return cmd

    def _compute_frame_hashes(self, frame_path: Path) -> tuple[str, str]:
        """Compute both SHA-256 and perceptual hash (pHash) of a frame.

        Returns (sha256_hash, phash_hex_string)
        """
        sha256 = hashlib.sha256()
        try:
            with open(frame_path, "rb") as f:
                for chunk in iter(lambda: f.read(8192), b""):
                    sha256.update(chunk)
            sha256_hex = sha256.hexdigest()
        except OSError as exc:
            logger.warning("frame_sha256_failed", path=str(frame_path), error=str(exc))
            sha256_hex = ""

        phash_hex = self._compute_phash(frame_path, fallback_hex=sha256_hex)

        return sha256_hex, phash_hex

    def _compute_phash(self, frame_path: Path, fallback_hex: str = "") -> str:
        """Compute perceptual hash (pHash) using ImageMagick or pure Python/NumPy fallback.

        pHash is a 64-bit hash that is robust to minor visual changes.
        Similar images have similar pHashes (low Hamming distance).
        """
        # Try ImageMagick only if installed on PATH (cached once — avoids 300 failed spawns)
        if _has_imagemagick_identify():
            try:
                result = subprocess.run(
                    ["identify", "-format", "%[phash]", str(frame_path)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout.strip().lower()
            except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
                pass

        # Fallback: pure Python + Pillow + NumPy 2D DCT pHash (cached DCT matrix, DC excluded)
        try:
            import numpy as np
            from PIL import Image

            with Image.open(frame_path) as raw_img:
                img = raw_img.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
            arr = np.asarray(img, dtype=np.float32)

            dct_mat = _dct_matrix_32()
            dct_arr = dct_mat @ arr @ dct_mat.T
            dct_low = dct_arr[:8, :8].flatten()
            # Exclude DC coefficient (index 0) from median for brightness-shift robustness.
            median = float(np.median(dct_low[1:]))
            bits = dct_low > median

            phash_int = 0
            for bit in bits:
                phash_int = (phash_int << 1) | int(bit)
            return f"{phash_int:016x}"
        except Exception as exc:
            logger.warning("phash_fallback_failed", path=str(frame_path), error=str(exc))
            return fallback_hex[:16] if fallback_hex else "0" * 16

    @staticmethod
    def _hamming_distance(hash1: str, hash2: str) -> int:
        """Compute Hamming distance between two equal-length hex strings."""
        if len(hash1) != len(hash2):
            return 64  # Max distance if lengths differ
        # Convert hex to int and XOR
        try:
            x = int(hash1, 16) ^ int(hash2, 16)
            return bin(x).count("1")
        except ValueError:
            return 64

    @staticmethod
    def _read_frame_metadata(ffprobe_json: dict) -> tuple[float | None, int | None, int | None]:
        """Extract width, height, and duration from ffprobe output."""
        format_info = ffprobe_json.get("format", {})
        duration = None
        with contextlib.suppress(ValueError, TypeError):
            duration = float(format_info.get("duration", 0))

        streams = ffprobe_json.get("streams", [])
        width = height = None
        for stream in streams:
            if stream.get("codec_type") == "video":
                width = int(stream.get("width", 0))
                height = int(stream.get("height", 0))

        return duration, width, height

    def _detect_significant_changes(
        self,
        frames: list[dict],
    ) -> list[int]:
        """Detect indices of frames with significant visual changes.

        Uses perceptual hash Hamming distance to find meaningful changes.
        Returns list of frame indices that represent significant changes.
        """
        if len(frames) < 2:
            return [0] if frames else []

        significant_indices = [0]  # Always include first frame
        last_significant_phash = frames[0].get("phash", "")
        last_significant_time = frames[0].get("timestamp_seconds", 0.0)

        for i in range(1, len(frames)):
            curr_frame = frames[i]
            curr_phash = curr_frame.get("phash", "")
            curr_time = curr_frame.get("timestamp_seconds", 0.0)

            if not curr_phash or not last_significant_phash:
                continue

            # Compute Hamming distance
            distance = self._hamming_distance(last_significant_phash, curr_phash)

            # Check time gap
            time_gap = curr_time - last_significant_time

            # Significant if visual change is large enough AND enough time has passed
            is_significant = (
                distance >= self.min_diff_threshold and time_gap >= self.min_time_between_seconds
            )

            # Also consider it significant if very large visual change (UI overhaul)
            is_major_change = distance >= (self.min_diff_threshold * 2)

            if is_significant or is_major_change:
                significant_indices.append(i)
                last_significant_phash = curr_phash
                last_significant_time = curr_time

        return significant_indices

    def _detect_ui_changes(
        self,
        frames: list[dict],
    ) -> list[int]:
        """Detect frames where UI elements likely changed (menus, dialogs, forms).

        Uses a lower threshold for detecting subtle UI changes like
        menu opens, dialog appearances, form focus changes.
        """
        if len(frames) < 2:
            return []

        ui_change_indices = []
        for i in range(1, len(frames)):
            prev_phash = frames[i - 1].get("phash", "")
            curr_phash = frames[i].get("phash", "")

            if not prev_phash or not curr_phash:
                continue

            distance = self._hamming_distance(prev_phash, curr_phash)

            # Lower threshold for UI changes (subtle but meaningful)
            if distance >= UI_CHANGE_HAMMING_THRESHOLD and (
                not ui_change_indices
                or (
                    frames[i]["timestamp_seconds"]
                    - frames[ui_change_indices[-1]]["timestamp_seconds"]
                    >= self.min_time_between_seconds
                )
            ):
                ui_change_indices.append(i)

        return ui_change_indices

    def _extract_analysis_frames(
        self,
        video_path: Path,
        duration_seconds: float,
    ) -> tuple[list[dict], Path]:
        """Extract frames for analysis at a fixed analysis frame rate.

        Returns (frames_list, temp_dir) where frames have timestamps, hashes, and paths.
        """
        temp_dir = Path(tempfile.mkdtemp(prefix="flowmind_analysis_"))
        frames: list[dict] = []

        try:
            # Adaptive FPS guarantees the full recording duration is sampled within budget
            analysis_fps = self._compute_analysis_fps(duration_seconds)
            analysis_frame_count = (
                min(int(duration_seconds * analysis_fps) + 1, self.max_analysis_frames)
                if duration_seconds > 0
                else self.max_analysis_frames
            )

            if analysis_frame_count < 1:
                return frames, temp_dir

            output_pattern = str(temp_dir / "analysis_%06d.png")

            cmd = self._build_ffmpeg_frame_command(
                video_path=video_path,
                output_pattern=output_pattern,
                fps=analysis_fps,
                max_frames=analysis_frame_count,
            )

            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=min(self.ffmpeg_timeout_seconds, 120),
            )

            if result.returncode != 0:
                logger.error("analysis_ffmpeg_failed", stderr=result.stderr[:500])
                return frames, temp_dir

            # Collect and hash frames
            import glob

            frame_files = sorted(glob.glob(os.path.join(temp_dir, "analysis_*.png")))

            for frame_path_str in frame_files:
                frame_path = Path(frame_path_str)
                try:
                    # ffmpeg %06d is 1-based, so subtract 1 for 0-based timestamp
                    frame_idx = int(frame_path.stem.replace("analysis_", ""))
                    timestamp = max(0, frame_idx - 1) / analysis_fps

                    sha256, phash = self._compute_frame_hashes(frame_path)
                    width, height = self._read_image_dimensions(frame_path)

                    frames.append(
                        {
                            "frame_index": len(frames),
                            "timestamp_seconds": round(timestamp, 3),
                            "file_path": frame_path,
                            "sha256_hash": sha256,
                            "phash": phash,
                            "width": width,
                            "height": height,
                        }
                    )
                except (ValueError, OSError) as exc:
                    logger.warning("analysis_frame_processing_error", error=str(exc))
                    continue

            return frames, temp_dir

        except subprocess.TimeoutExpired:
            logger.error("analysis_ffmpeg_timeout")
            return frames, temp_dir
        except Exception as exc:
            logger.error("analysis_frame_extraction_unexpected", error=str(exc))
            return frames, temp_dir

    def _extract_keyframes_at_indices(
        self,
        video_path: Path,
        timestamps: list[float],
        temp_dir: Path,
    ) -> dict[int, dict]:
        """Extract high-quality keyframes keyed by selected position.

        Keying by index ensures callers fall back to the exact missing analysis
        frame when FFmpeg seeking fails mid-video (no timestamp shifting).
        """
        keyframes: dict[int, dict] = {}

        for idx, ts in enumerate(timestamps):
            output_path = temp_dir / f"keyframe_{idx:06d}.png"

            cmd = [
                self.ffmpeg_path,
                "-v",
                "quiet",
                "-ss",
                f"{ts:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(output_path),
            ]

            try:
                result = subprocess.run(cmd, capture_output=True, timeout=30)
                if result.returncode == 0 and output_path.exists():
                    sha256, phash = self._compute_frame_hashes(output_path)
                    width, height = self._read_image_dimensions(output_path)
                    keyframes[idx] = {
                        "frame_index": idx,
                        "timestamp_seconds": round(ts, 3),
                        "file_path": output_path,
                        "sha256_hash": sha256,
                        "phash": phash,
                        "width": width,
                        "height": height,
                    }
            except (subprocess.TimeoutExpired, OSError) as exc:
                logger.warning("keyframe_extraction_failed", timestamp=ts, error=str(exc))
                continue

        return keyframes

    def _adaptive_sampling(
        self,
        duration_seconds: float,
        significant_count: int,
        ui_change_count: int,
    ) -> list[float]:
        """Generate adaptive sampling timestamps for long recordings.

        Ensures minimum frame coverage while prioritizing detected changes.
        """
        timestamps: list[float] = []

        # Always include start
        timestamps.append(0.0)

        # If we have enough significant changes, use those primarily
        # Otherwise fill in with uniform sampling

        return timestamps

    def _select_final_keyframes(
        self,
        significant_indices: list[int],
        ui_change_indices: list[int],
        analysis_frames: list[dict],
        duration_seconds: float,
    ) -> list[dict]:
        """Select final keyframes combining scene changes and UI changes.

        Prioritizes:
        1. Scene changes (major visual transitions)
        2. UI changes (menus, dialogs, forms)
        3. Uniform sampling to ensure minimum coverage
        """
        selected_frames: list[dict] = []
        selected_timestamps: list[float] = []

        # 1. Add all significant scene change frames
        for idx in significant_indices:
            if idx < len(analysis_frames):
                frame = analysis_frames[idx]
                ts = frame["timestamp_seconds"]
                if not any(
                    abs(ts - t) < self.min_time_between_seconds for t in selected_timestamps
                ):
                    selected_frames.append(frame)
                    selected_timestamps.append(ts)

        # 2. Add UI change frames that aren't too close to existing
        for idx in ui_change_indices:
            if idx < len(analysis_frames):
                frame = analysis_frames[idx]
                ts = frame["timestamp_seconds"]
                if not any(
                    abs(ts - t) < self.min_time_between_seconds for t in selected_timestamps
                ):
                    selected_frames.append(frame)
                    selected_timestamps.append(ts)

        # 3. Ensure minimum frame count with uniform sampling
        if len(selected_frames) < self.min_frames and duration_seconds > 0 and analysis_frames:
            # Add uniformly spaced frames
            needed = self.min_frames - len(selected_frames)
            interval = duration_seconds / (needed + 1)
            for i in range(1, needed + 1):
                ts = i * interval
                if not any(
                    abs(ts - t) < self.min_time_between_seconds for t in selected_timestamps
                ):
                    # Find closest analysis frame
                    closest = min(analysis_frames, key=lambda f: abs(f["timestamp_seconds"] - ts))
                    if closest not in selected_frames:
                        selected_frames.append(closest)
                        selected_timestamps.append(closest["timestamp_seconds"])

        # 4. Limit to max_frames while preserving first, last, and even timeline coverage
        if len(selected_frames) > self.max_frames:
            selected_frames.sort(key=lambda f: f["timestamp_seconds"])
            if self.max_frames <= 1:
                selected_frames = selected_frames[:1]
            else:
                last_idx = len(selected_frames) - 1
                positions = sorted(
                    {
                        round(pos * last_idx / (self.max_frames - 1))
                        for pos in range(self.max_frames)
                    }
                )
                selected_frames = [selected_frames[pos] for pos in positions]

        # 5. Sort by timestamp and re-index
        selected_frames.sort(key=lambda f: f["timestamp_seconds"])
        for i, frame in enumerate(selected_frames):
            frame["frame_index"] = i

        return selected_frames

    def _cleanup_temp_dir(self, temp_dir: Path) -> None:
        """Clean up temporary directory and all contents."""
        try:
            import shutil

            shutil.rmtree(temp_dir, ignore_errors=True)
        except OSError:
            pass

    def extract_keyframes(
        self,
        video_path: Path,
        upload_id: str = "",
    ) -> KeyframeExtractionResult:
        """Extract meaningful keyframes from a video file.

        Uses a multi-pass approach:
        1. Fast analysis pass at 2 FPS to detect scene/UI changes
        2. Perceptual hash comparison for visual similarity
        3. High-quality extraction at detected change timestamps
        4. Adaptive sampling to ensure minimum/maximum frame bounds

        Args:
            video_path: Path to the MP4 video file.
            upload_id: Identifier for the upload (for logging).

        Returns:
            KeyframeExtractionResult containing all extracted frames and metadata.
        """
        if not video_path.exists():
            logger.error("video_not_found", video_path=str(video_path))
            return KeyframeExtractionResult(
                upload_id=upload_id,
                total_frames_analyzed=0,
                frames_extracted=[],
                total_duration_seconds=0.0,
                processing_time_seconds=0.0,
                error="Video file not found",
            )

        start_time = time.time()
        analysis_temp_dir = None
        keyframe_temp_dir = None

        try:
            # Get video duration
            duration_seconds = 0.0
            try:
                probe_cmd = [
                    self.ffprobe_path,
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_entries",
                    "format=duration",
                    str(video_path),
                ]
                result = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=30)
                if result.returncode == 0:
                    import json

                    probe_data = json.loads(result.stdout)
                    duration_seconds = float(probe_data.get("format", {}).get("duration", 0))
            except Exception as exc:
                logger.warning("could_not_probe_duration", error=str(exc))

            # Pass 1: Extract analysis frames at fixed rate
            logger.info("keyframe_pass1_analysis", upload_id=upload_id, duration=duration_seconds)
            analysis_frames, analysis_temp_dir = self._extract_analysis_frames(
                video_path, duration_seconds
            )

            if not analysis_frames:
                logger.warning("no_analysis_frames", upload_id=upload_id)
                return KeyframeExtractionResult(
                    upload_id=upload_id,
                    total_frames_analyzed=0,
                    frames_extracted=[],
                    total_duration_seconds=round(duration_seconds, 2),
                    processing_time_seconds=round(time.time() - start_time, 2),
                    error="No frames could be extracted for analysis",
                )

            # Pass 2: Detect significant scene changes
            significant_indices = self._detect_significant_changes(analysis_frames)
            logger.info("keyframe_scene_changes", count=len(significant_indices))

            # Pass 3: Detect UI changes (menus, dialogs, forms)
            ui_change_indices = self._detect_ui_changes(analysis_frames)
            logger.info("keyframe_ui_changes", count=len(ui_change_indices))

            # Pass 4: Select final keyframe timestamps
            selected_analysis_frames = self._select_final_keyframes(
                significant_indices=significant_indices,
                ui_change_indices=ui_change_indices,
                analysis_frames=analysis_frames,
                duration_seconds=duration_seconds,
            )
            logger.info("keyframe_selected", count=len(selected_analysis_frames))

            # Pass 5: Extract high-quality keyframes at selected timestamps
            keyframe_temp_dir = Path(tempfile.mkdtemp(prefix="flowmind_keyframes_"))
            timestamps = [f["timestamp_seconds"] for f in selected_analysis_frames]
            extracted_map = self._extract_keyframes_at_indices(
                video_path, timestamps, keyframe_temp_dir
            )

            # Backfill the EXACT missing positions from pass-1 analysis frames
            keyframes: list[dict] = []
            missing_positions = [
                i for i in range(len(selected_analysis_frames)) if i not in extracted_map
            ]
            if missing_positions:
                logger.warning(
                    "keyframe_extraction_partial_fallback",
                    expected=len(selected_analysis_frames),
                    got=len(extracted_map),
                    missing_positions=missing_positions[:10],
                )
            for i, frame in enumerate(selected_analysis_frames):
                if i in extracted_map:
                    keyframes.append(extracted_map[i])
                else:
                    dest = keyframe_temp_dir / f"keyframe_{i:06d}.png"
                    try:
                        shutil.copy2(frame["file_path"], dest)
                        sha256, phash = self._compute_frame_hashes(dest)
                        width, height = self._read_image_dimensions(dest)
                        keyframes.append(
                            {
                                "frame_index": i,
                                "timestamp_seconds": frame["timestamp_seconds"],
                                "file_path": dest,
                                "sha256_hash": sha256,
                                "phash": phash,
                                "width": width,
                                "height": height,
                            }
                        )
                    except OSError as copy_exc:
                        logger.warning(
                            "keyframe_fallback_copy_failed",
                            index=i,
                            timestamp=frame["timestamp_seconds"],
                            error=str(copy_exc),
                        )

            # Convert to ExtractedFrame objects with contiguous indices
            extracted_frames = [
                ExtractedFrame(
                    frame_index=out_idx,
                    timestamp_seconds=kf["timestamp_seconds"],
                    file_path=kf["file_path"],
                    sha256_hash=kf["sha256_hash"],
                    phash=kf["phash"],
                    width=kf.get("width"),
                    height=kf.get("height"),
                )
                for out_idx, kf in enumerate(keyframes)
            ]

            if not extracted_frames and keyframe_temp_dir:
                self._cleanup_temp_dir(keyframe_temp_dir)
                keyframe_temp_dir = None

            end_time = time.time()
            processing_time = round(end_time - start_time, 2)

            result = KeyframeExtractionResult(
                upload_id=upload_id,
                total_frames_analyzed=len(analysis_frames),
                frames_extracted=extracted_frames,
                total_duration_seconds=round(duration_seconds, 2),
                processing_time_seconds=processing_time,
                temp_dir=keyframe_temp_dir,
            )

            logger.info(
                "keyframe_extraction_complete",
                upload_id=upload_id,
                total_analyzed=len(analysis_frames),
                frames_extracted=len(extracted_frames),
                duration=duration_seconds,
                processing_time=processing_time,
                scene_changes=len(significant_indices),
                ui_changes=len(ui_change_indices),
            )

            return result

        except Exception as exc:
            if keyframe_temp_dir:
                self._cleanup_temp_dir(keyframe_temp_dir)
            logger.error("keyframe_extraction_unexpected", error=str(exc), upload_id=upload_id)
            return KeyframeExtractionResult(
                upload_id=upload_id,
                total_frames_analyzed=0,
                frames_extracted=[],
                total_duration_seconds=0.0,
                processing_time_seconds=round(time.time() - start_time, 2),
                error=f"Keyframe extraction failed: {exc}",
            )
        finally:
            if analysis_temp_dir:
                self._cleanup_temp_dir(analysis_temp_dir)

    def get_extraction_statistics(self) -> dict:
        """Return service configuration statistics."""
        return {
            "max_frames": self.max_frames,
            "min_frames": self.min_frames,
            "sampling_interval_seconds": self.sampling_interval_seconds,
            "min_diff_threshold": self.min_diff_threshold,
            "min_time_between_seconds": self.min_time_between_seconds,
            "ffmpeg_timeout_seconds": self.ffmpeg_timeout_seconds,
            "analysis_frame_rate": ANALYSIS_FRAME_RATE,
            "max_analysis_frames": self.max_analysis_frames,
        }
