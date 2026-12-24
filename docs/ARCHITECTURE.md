# FlowMind — System Architecture

FlowMind converts narrated or silent software screen recordings into structured, evidence-backed workflows, SOPs, FAQs, and exportable Markdown/PDF documentation with embedded screenshots.

## High-Level System Architecture

```mermaid
flowchart LR
    subgraph Client["Next.js 15 Frontend (React 18 + TS + Tailwind)"]
        UI["Pages: / · /login · /dashboard · /upload · /processing · /results · /recordings"]
        API["Consolidated API Client (api-client.ts + api.ts)"]
        TQ["TanStack Query v5 Cache & Polling"]
        UI --> TQ --> API
    end

    subgraph Backend["FastAPI Backend (Clean Architecture)"]
        Routes["API v1 Routers (auth, uploads, jobs, workflow, regen, exports)"]
        Deps["Auth / Ownership / Rate Limiter / DI"]
        Services["Services (Upload, Pipeline, Auth, Keyframe, Vision, Whisper, Reasoning, Docs)"]
        Repos["Repositories (Upload, Job, Workflow)"]
        Routes --> Deps --> Services --> Repos
    end

    subgraph AI["Media & AI Processing Pipeline"]
        FF["FFmpeg / FFprobe (metadata, thumbnail, audio, keyframes)"]
        WH["Faster-Whisper (local CPU int8 speech-to-text)"]
        GV["Gemini 2.5 Flash Vision (structured JSON responseSchema)"]
        MR["Multimodal Reasoning (correlation, dedup, uncertainty, conflicts)"]
        GD["Gemini 2.5 Flash Docs (documentation, SOP, FAQ, summary)"]
        FF --> GV
        FF --> WH
        GV --> MR
        WH --> MR
        MR --> GD
    end

    subgraph Data["Persistence & Storage"]
        DB[("SQLite (local) / PostgreSQL (deploy)\nusers, sessions, api_keys, uploads,\nprocessing_jobs, workflows, workflow_steps, annotations")]
        FS["Local Storage\nMP4 uploads · thumbnails · PNG keyframes + manifest.json"]
    end

    subgraph Export["Exports"]
        MD["Markdown Bundle (.md)"]
        PDF["PDF Bundle (.pdf via fpdf2 + embedded PNG frames)"]
    end

    API -->|"REST + JWT Bearer / 401 Refresh"| Routes
    Repos --> DB
    Services --> FS
    Services --> AI
    Services --> Export
```

## End-to-End Processing Sequence

```mermaid
sequenceDiagram
    actor User
    participant FE as Next.js Frontend
    participant API as FastAPI API
    participant DB as SQLite / Postgres
    participant BG as Background Pipeline
    participant FF as FFmpeg / FFprobe
    participant WH as Faster-Whisper
    participant GM as Gemini 2.5 Flash

    User->>FE: Upload MP4 (drag-and-drop / picker)
    FE->>API: POST /api/v1/uploads (XHR progress + Bearer JWT)
    API->>DB: Insert uploads + processing_jobs (queued, unique active guard)
    API-->>FE: 201 { upload_id, status: "uploaded" }
    API->>BG: Schedule run_pipeline_in_background(upload_id, job_id)

    BG->>DB: Atomically claim job (attempt_count + 1) & upload
    BG->>FF: Extract keyframes (15%) & persist PNGs + manifest
    BG->>GM: Visual analysis per non-duplicate frame (35%)
    BG->>FF: Check audio stream & extract WAV (55%)
    BG->>WH: Transcribe audio with segment timestamps
    BG->>MR: Correlate audio & visual evidence, flag uncertainty/conflicts (70%)
    BG->>BG: Reconstruct ordered steps + quality evaluation (80%)
    BG->>GM: Generate JSON docs/SOP/FAQ/summary grounded in steps (90%)
    BG->>DB: Persist workflow, workflow_steps, docs (95%) -> completed (100%)

    loop Every 4s until terminal
        FE->>API: GET /uploads/{id} & GET /uploads/{id}/job
        API-->>FE: Real status, stage, progress_percent, attempt_count
    end

    User->>FE: Edit step, add review notes, approve / bulk approve
    FE->>API: PUT /workflow/{step_id} · /approve · /approve-all
    User->>FE: Regenerate Docs (confirmation modal)
    FE->>API: POST /documentation/regenerate { confirm_overwrite: true }
    API->>GM: Grounded regeneration from latest canonical steps
    API->>DB: Atomic update of summary/documentation/sop/faq
    User->>FE: Export PDF or Markdown
    FE->>API: GET /export/pdf or /export/markdown
    API-->>FE: Branded PDF (with embedded step screenshots) or Markdown
```

## Layer Responsibilities

- **API Layer (`backend/app/api/v1/`)**: Strict HTTP boundary validating Pydantic schemas, enforcing JWT/API-key auth, ownership checks (`404` on unowned resources), and sliding-window rate limits.
- **Services Layer (`backend/app/services/`)**: Owns business rules and AI orchestration.
  - `keyframe_service.py`: Adaptive full-duration FPS sampling, DC-excluded pHash deduplication, cached 32×32 DCT matrix, index-keyed fallback backfill, guaranteed temp cleanup.
  - `visual_analysis_service.py`: Gemini 2.5 Flash structured JSON (`responseSchema`) + Pydantic validation, Pillow downscaling/JPEG optimization, near-duplicate frame skipping, fatal `401`/`403` fail-fast, partial-failure ratio threshold (`>50%`).
  - `transcription_service.py`: Local Faster-Whisper (`base`) returning timestamped segments; pipeline continues visual-only when a recording has no audio stream.
  - `multimodal_reasoning_service.py`: Temporal audio-visual correlation, UI-element/action agreement scoring, word-boundary contradiction detection, trailing-filler-free imperative title extraction preserving UI casing, overlapping visual-only deduplication, and explicit uncertainty flags.
  - `document_generation_service.py` & `gemini_utils.py`: Shared bounded exponential backoff with jitter (`429/500/502/503/504`), Gemini 2.5 `thought: true` filtering, `finishReason` / `promptFeedback` validation, prompt-injection-resistant untrusted evidence framing.
- **Repositories & Models (`backend/app/repositories/`, `backend/app/models/`)**: Atomic state transitions (`claim_for_processing`, `reset_for_retry` with orphan workflow cleanup, `enqueue_for_upload`, `claim_job`, `recover_stale_jobs`, atomic `sessions.revoked_at IS NULL` refresh rotation, single-transaction step edits).
- **Database Migrations (`backend/alembic/versions/`)**: 13 linear revisions from `0001` through `add_processing_jobs`, using timezone-aware timestamps and non-native enums for SQLite and PostgreSQL compatibility.
- **Exports (`backend/app/utils/export.py`)**: Self-contained Markdown and PDF generators rendering canonical reviewed steps, timestamps, confidence, evidence classifications, uncertainty/conflict warnings, review notes, formatted Markdown blocks, Unicode normalization, page footers, and embedded PNG keyframe screenshots.

## Reliability & Security Controls

| Control | Implementation |
| --- | --- |
| Password hashing | Argon2id + timing-safe dummy verify on absent/inactive login users |
| JWT sessions | Short-lived HS256 access tokens + rotating refresh tokens with `jti` and atomic conditional revocation (`WHERE revoked_at IS NULL`) |
| API keys | SHA-256 hashed at rest, constant-time compare, fail-closed `401` when invalid `X-API-Key` header is sent |
| Ownership & file safety | Owner checks across uploads, jobs, frames, thumbnails, workflows, regeneration, and exports; `.resolve()` directory containment checks |
| Rate limiting | Bounded `InMemoryRateLimiter` (`rate_limit_max_keys=10_000`), ignores spoofable `X-Forwarded-For` unless `trust_proxy_headers=True` |
| Durable jobs | `processing_jobs` table with partial unique index (`uq_processing_jobs_active_upload`) and startup crash recovery |
