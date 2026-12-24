# FlowMind — 3–5 Minute Demo Script & Interview Talking Points

**Target Duration**: 3:30–4:30 minutes  
**Audience**: Hiring managers, startup founders, staff/senior engineering interviewers  
**Demo Recording**: `cloudpulse_api_key_walkthrough.mp4` (25s, 1280×720 narrated software walkthrough: *CloudPulse Console → Settings → API Keys → Create API Key → Copy Secret*)

---

## Live Demo Script (3–5 Minutes)

### [0:00 – 0:40] Problem Statement & Positioning
- **Screen**: Landing page (`http://localhost:3000/`) → click **Dashboard** (`/dashboard`).
- **Talk track**:
  > "Software teams record walkthroughs constantly, but turning them into accurate, maintainable SOPs is still tedious manual work. Standard AI video summarizers just pass a transcript to an LLM — they miss UI labels, can't link steps to screenshots, hide uncertainty, and drift whenever a human edits a step."
  >
  > "FlowMind is an evidence-backed video-to-documentation engine. It pairs local Faster-Whisper transcription with Gemini 2.5 Flash vision, correlates audio and UI events along a shared timeline, surfaces uncertainty for human review, and exports clean Markdown and PDF guides with embedded step screenshots."

### [0:40 – 1:25] Upload & Real-Time Durable Job Processing
- **Screen**: `/upload` → drop in `cloudpulse_api_key_walkthrough.mp4` → click **View status** → `/processing/[uploadId]`.
- **Talk track**:
  > "Uploading validates the file extension, MIME type, size limit, and rejects empty files with `422`. It streams via XHR with real upload progress and automatic JWT refresh on `401`."
  >
  > "On the backend, FFmpeg extracts metadata and a thumbnail, and FlowMind writes a persistent row into `processing_jobs` guarded by a cross-DB partial unique active-job index so duplicate jobs can't run simultaneously. Every progress percentage and stage chip on this screen comes straight from the database job row — Keyframes (15%), Visual AI (35%), Whisper (55%), Reasoning (70%), Workflow (80%), Docs AI (90%), Persist (95%), Done (100%)."

### [1:25 – 2:15] Multimodal Results & Synchronized Evidence Viewer
- **Screen**: `/results/[uploadId]` → briefly preview `Summary`, `Documentation`, `SOP`, `FAQ`, `Transcript`, then focus on **`Evidence`**.
- **Talk track**:
  > "Rather than one giant blob of text, FlowMind produces structured views grounded in canonical steps. In the Evidence Viewer, every step links to its timestamp range, confidence score, verbatim Whisper transcript segment, and extracted PNG screenshots served through authenticated, ownership-checked endpoints."
  >
  > "Click the **Warnings** tab: any step with low visual confidence, missing evidence, or audio-visual contradictions is surfaced directly — matching the `Has warnings` indicator on the step card so editors immediately know what needs a closer look."

### [2:15 – 3:05] Human-in-the-Loop Editing, Approvals & Bulk Approval
- **Screen**: Click **Review & Approve** (`/recordings/[uploadId]`). Edit Step 1's title and add a review note, approve it individually (or show `Edit (re-opens review)`), filter by `Edited` / `Needs review`, and open **Approve all**.
- **Talk track**:
  > "In the review workspace, editors own the final truth. Editing an already-approved step safely reopens it for review and moves it under the `Edited` filter. Clicking **Approve all** runs in a single atomic transaction and intentionally skips steps that are uncertain, conflicting, low-confidence, or flagged `review_required` — preventing accidental rubber-stamping."

### [3:05 – 3:45] Grounded Regeneration (No Contradicting Old Prose)
- **Screen**: Return to `/results/[uploadId]` → **Regenerate Docs** → pause on the confirmation dialog → confirm (or cancel if conserving API quota).
- **Talk track**:
  > "When you edit a step and click **Regenerate Docs**, the API enforces an explicit `confirm_overwrite` guard (`409 Conflict` if omitted) and preserves existing docs unchanged if the upstream Gemini call fails (`502`). Existing step approvals survive untouched."
  >
  > "Most importantly, the numbered SOP isn't left to LLM paraphrasing — FlowMind renders it deterministically from the canonical workflow steps without internal `[edited]`/`[approved]` tags, keeping your exact edited titles, reviewer notes, and uncertainty warnings with zero contradicting old text."

### [3:45 – 4:15] Publication-Ready Exports
- **Screen**: Download **Markdown** and **PDF** on `/results/[uploadId]`. Open the PDF showing formatted headings, metadata header, reviewer notes, uncertainty notes, and embedded step screenshots.
- **Talk track**:
  > "Both exports pull directly from the latest reviewed workflow state — clean Markdown for Git or Notion, and a PDF with page footers and actual PNG screenshots embedded beside each step."

---

## Interview Talking Points

### 1. Why Not Just Send the Video Transcript to an LLM?
- Transcripts alone miss silent UI actions, exact button labels, dialog state transitions, and acronyms that speech-to-text mishears.
- Example from testing: local Faster-Whisper `base` initially transcribed `"CI Pipeline"` as `"Cipypline"`. Adding a configurable, general software-walkthrough `WHISPER_INITIAL_PROMPT` vocabulary hint fixed it locally (`"CI pipeline"`) without changing the model size or hardcoding specific phrases.

### 2. AI Reliability & Structured Outputs
- Both Gemini vision and document-generation calls use OpenAPI `responseSchema` structured JSON + Pydantic validation, skip `thought: true` response parts, check `finishReason` / `promptFeedback`, wrap untrusted evidence text separately from instructions, and retry transient `429`/`5xx`/network errors with bounded exponential backoff + jitter (respecting `Retry-After`).
- Auth errors (`401`/`403`) fail fast rather than wasting retries.
- On regeneration failure (`502`), existing persisted documents and approval states remain completely untouched.

### 3. Multimodal Reasoning & Data Integrity
- Adaptive keyframe extraction scales FPS across the full video duration, deduplicates near-identical frames with DC-excluded perceptual hashing (pHash) + cached 32×32 DCT, and cleans up temp files in `finally` blocks.
- Correlated steps distinguish corroborated (`both`), `audio`-only, `visual`-only, `inferred`, and `uncertain` evidence explicitly.
- Database-level `processing_jobs` enforces single active job per upload via a cross-DB partial unique index, supports atomic claiming, and marks interrupted jobs `failed` on startup recovery.

### 4. Security & Honest Engineering Trade-offs
- **Implemented**: Argon2id password hashing with timing-safe dummy login verification, rotating JWT refresh tokens (`jti` + atomic `WHERE revoked_at IS NULL` conditional update), SHA-256 hashed API keys, ownership checks on every upload/frame/workflow/export route, `tmp_path` test isolation in `conftest.py`, and CI with zero real API keys.
- **Known trade-offs (state honestly in interviews)**:
  - Jobs still execute in-process via FastAPI `BackgroundTasks` rather than a dedicated worker daemon. On restart, interrupted jobs are marked `failed` for explicit retry.
  - Browser tokens use `localStorage` for simplicity; multi-tenant production hosting should move refresh tokens to `HttpOnly; Secure; SameSite=Lax` cookies with CSRF protection.
  - Rate limiting is in-memory per process (bounded, proxy-safe); multi-instance deployments need Redis-backed limiting.
  - `ffprobe` rejects corrupt MP4 payloads after upload rather than checking `ftyp` magic bytes upfront (empty `0`-byte files and invalid extension/MIME types are rejected immediately with `422`).
