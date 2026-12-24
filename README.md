# FlowMind — Evidence-Backed Video-to-Documentation Platform

**FlowMind** transforms software screen recordings, tutorials, and product walkthroughs into structured, reproducible, evidence-backed workflows, SOPs, FAQs, and exportable **Markdown** and **PDF** documentation (with embedded step screenshots).

Unlike ordinary video summarizers that feed a raw transcript into an LLM, FlowMind combines **local Faster-Whisper speech transcription** with **Gemini 2.5 Flash visual understanding**, correlates audio and UI events along a shared timeline, flags uncertainty and contradictions for human review, and keeps documentation grounded in user-edited and approved workflow steps.

---

## Key Features

- **Real Video Ingestion**: Drag-and-drop MP4 upload with client + server validation, XHR progress tracking, cancel/retry, FFmpeg metadata extraction, thumbnail generation, and safe ownership-scoped file serving.
- **Adaptive Keyframe Extraction**: Full-duration FPS sampling, DC-excluded perceptual-hash (pHash) deduplication, cached 32×32 DCT computation, index-keyed fallback timestamps, and guaranteed temporary file cleanup.
- **Dual-Modal AI Pipeline**:
  - **Audio**: Local Faster-Whisper (`base`, CPU `int8`) with timestamped segments; automatically falls back to visual-only processing for silent recordings.
  - **Visual**: Gemini 2.5 Flash REST API with OpenAPI `responseSchema` structured JSON, Pydantic validation, Pillow image downscaling, near-duplicate frame skipping, and fatal auth (`401`/`403`) fail-fast handling.
  - **Multimodal Reasoning**: Temporal audio-visual correlation, UI element/action agreement scoring, word-boundary contradiction checks, overlapping duplicate-step merging, clean imperative step titles preserving UI casing, and explicit uncertainty tracking.
- **Durable Processing Jobs**: Database-backed `processing_jobs` table (`queued` → `claimed` → `processing` → `completed`/`failed`) with cross-DB partial unique active-job guard, atomic claiming, bounded retry counts, real stage progress bars, and startup crash recovery.
- **Evidence-Backed Review Workspace**: Filterable workflow steps, inline step editor (re-opens approved steps cleanly), per-step review notes, atomic bulk approval (safely skipping uncertain/flagged steps), and synchronized transcript + screenshot Evidence Viewer.
- **Grounded Documentation Regeneration**: User-triggered **Regenerate Docs** rebuilds narrative Summary, Documentation, SOP, and FAQ sections from the latest canonical workflow steps with API-enforced overwrite confirmation (`409 Conflict`) and rollback-safe preservation if upstream AI fails (`502`).
- **Publication-Ready Exports**: Downloadable **Markdown** bundles and **PDF** guides (`fpdf2`) featuring metadata headers, evidence coverage, timestamps, review status, uncertainty/conflict callouts, review notes, page footers, and **embedded keyframe screenshots**.
- **Security & Auth**: Argon2id password hashing with timing-safe dummy verification, HS256 JWT access tokens + rotating refresh tokens (`jti` + atomic `WHERE revoked_at IS NULL` revocation), SHA-256 API keys (fail-closed `401` on invalid `X-API-Key`), ownership checks on every resource, and bounded proxy-safe rate limiting.

---

## Screenshots

Captured live from the running Next.js 15 frontend (`1280×800`) against a live FastAPI backend processing a 25-second narrated software walkthrough ([cloudpulse_create_api_key.mp4](docs/samples/cloudpulse_create_api_key.md)).

### Dashboard & Workspace KPIs
![FlowMind Dashboard](docs/screenshots/01-dashboard.png)

### Upload Experience
![FlowMind Upload](docs/screenshots/02-upload.png)

### Real-Time Durable Job Processing
![FlowMind Processing Stages](docs/screenshots/03-processing.png)

### Generated Documentation Workspace
![FlowMind Documentation Results](docs/screenshots/04-results-documentation.png)

### Synchronized Evidence Viewer
![FlowMind Evidence Viewer](docs/screenshots/05-evidence-viewer.png)

### Workflow Review & Approval
![FlowMind Workflow Review](docs/screenshots/06-workflow-review.png)

### Inline Documentation Editor
![FlowMind Inline Step Editor](docs/screenshots/07-documentation-editor.png)

### Safe Documentation Regeneration Confirmation
![FlowMind Regenerate Confirmation Dialog](docs/screenshots/08-regenerate-docs-dialog.png)

Sample exported artifacts (public-safe demo data):
- [cloudpulse_create_api_key.md](docs/samples/cloudpulse_create_api_key.md)
- [cloudpulse_create_api_key.pdf](docs/samples/cloudpulse_create_api_key.pdf) (435 KB, 5 embedded step screenshots)

---

## Architecture

Full sequence diagram, layer details, and security controls: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**

```mermaid
flowchart LR
    FE["Next.js 15 Frontend\nReact 18 · TS · Tailwind · TanStack Query"]
    API["FastAPI API v1\nAuth · Uploads · Jobs · Workflow · Regen · Export"]
    FF["FFmpeg / FFprobe\nKeyframes · Audio · Thumbnails"]
    WH["Faster-Whisper\nLocal Speech-to-Text"]
    GV["Gemini 2.5 Flash\nVision & Doc Generation"]
    MR["Multimodal Reasoning\nCorrelation · Dedup · Uncertainty"]
    DB[("SQLite / PostgreSQL\nprocessing_jobs · workflows · uploads")]
    EX["Exports\nMarkdown & PDF + Embedded PNGs"]

    FE -->|"REST + JWT Bearer / 401 Refresh"| API
    API --> DB
    API --> FF
    FF --> WH
    FF --> GV
    WH --> MR
    GV --> MR
    MR --> GV
    GV --> DB
    DB --> EX
```

---

## Technology Stack

- **Backend**: Python 3.11/3.12, FastAPI, Poetry, SQLAlchemy 2.0 async, Alembic (13 migrations), Pydantic v2, httpx, Argon2id (`argon2-cffi`), python-jose, structlog, fpdf2, Pillow, NumPy
- **AI & Media**: FFmpeg / FFprobe, Faster-Whisper (`base`, CPU `int8`), Google Gemini 2.5 Flash REST API (structured JSON schemas + jittered backoff retries)
- **Frontend**: Next.js 15 (App Router), React 18, TypeScript, Tailwind CSS, TanStack Query v5, Framer Motion, Lucide Icons, Vitest + Testing Library
- **Database**: SQLite (`aiosqlite`) for local dev; PostgreSQL (`asyncpg`) configured for deployment & CI

---

## Local Setup & Running Instructions

### Prerequisites
- Python 3.11+ and [Poetry](https://python-poetry.org/)
- Node.js 20+ and npm (`package-lock.json` is committed)
- **FFmpeg** and **FFprobe** on `PATH`
- A Google **Gemini API key** (`GEMINI_API_KEY`) for visual analysis and doc generation

### 1. Backend

```bash
cd backend
poetry install
cp .env.example .env
# Set GEMINI_API_KEY and a strong SECRET_KEY in backend/.env
poetry run alembic upgrade head
poetry run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- API base URL: `http://127.0.0.1:8000`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

### 2. Frontend

```bash
cd frontend
npm ci
cp .env.example .env.local
# Confirm NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
npm run dev
```

*(On Windows PowerShell where script execution policy blocks `npm.ps1`, use `npm.cmd` instead of `npm`.)*

- Web app: `http://localhost:3000`

### 3. Docker Compose (optional)

`docker-compose.yml` and `frontend/Dockerfile` are aligned to `npm` (matching `frontend/package-lock.json`), targeting PostgreSQL 16, Redis 7, Qdrant, FastAPI, and Next.js. *(Docker/PostgreSQL builds were not executed on the Windows development machine where `docker` and `postgres` are not installed.)*

---

## API Overview

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Health check |
| `POST` | `/api/v1/auth/register` | Register account & issue JWT pair |
| `POST` | `/api/v1/auth/login` | Sign in (email or username) |
| `POST` | `/api/v1/auth/refresh` | Atomically rotate refresh & access tokens |
| `POST` | `/api/v1/auth/logout` | Revoke active refresh session(s) |
| `GET` | `/api/v1/auth/me` | Fetch current user profile |
| `POST/GET/DELETE` | `/api/v1/auth/api-keys` | Manage personal SHA-256 hashed API keys |
| `POST` | `/api/v1/uploads` | Upload MP4 and enqueue durable processing job |
| `GET` | `/api/v1/uploads` | List authenticated user's uploads (paginated) |
| `GET` | `/api/v1/uploads/{id}` | Fetch upload metadata & status |
| `GET` | `/api/v1/uploads/{id}/job` | Fetch durable processing job stage & progress |
| `POST` | `/api/v1/uploads/{id}/retry` | Atomically retry failed upload & clean orphan workflow |
| `GET` | `/api/v1/uploads/{id}/results` | Fetch generated docs, transcript segments, frames & steps |
| `GET` | `/api/v1/uploads/{id}/thumbnail` | Fetch authenticated thumbnail JPEG |
| `GET` | `/api/v1/uploads/{id}/frames/{idx}` | Fetch authenticated extracted keyframe PNG |
| `GET` | `/api/v1/uploads/{id}/workflow` | Fetch canonical workflow and ordered steps |
| `PUT` | `/api/v1/uploads/{id}/workflow/{step_id}` | Edit a step (atomic; re-opens approved steps) |
| `PUT` | `/api/v1/uploads/{id}/workflow/{step_id}/approve` | Approve or reject a single step |
| `PUT` | `/api/v1/uploads/{id}/workflow/approve-all` | Atomically bulk-approve eligible steps only |
| `POST` | `/api/v1/uploads/{id}/documentation/regenerate` | Regenerate docs from canonical steps (`confirm_overwrite`) |
| `GET` | `/api/v1/uploads/{id}/export/markdown` | Download Markdown bundle |
| `GET` | `/api/v1/uploads/{id}/export/pdf` | Download PDF bundle with embedded step screenshots |

---

## Testing & Quality Tooling

### Backend
```bash
cd backend
poetry run ruff check .
poetry run black --check .
poetry run python -m compileall -q app tests
poetry run alembic heads
poetry run pytest -q --no-header
```

### Frontend
```bash
cd frontend
npm run lint
npm run type-check
npm test
npm run build
```

---

## Documentation & Showcase Assets

- **[Architecture & Sequence Diagrams](docs/ARCHITECTURE.md)**
- **[3–5 Minute Demo Script & Interview Talking Points](docs/DEMO.md)**

---

## Known Limitations

- **Single-process job execution**: Jobs are persisted and atomically claimable in `processing_jobs`, but still execute inside the FastAPI process via `BackgroundTasks`. On restart, interrupted jobs are marked `failed` for explicit retry rather than auto-resumed by a separate worker process.
- **Browser token storage**: Access/refresh tokens are stored in `localStorage` for simplicity; a migration to `HttpOnly; Secure; SameSite=Lax` refresh cookies with CSRF protection is recommended prior to multi-tenant production hosting.
- **Speech recognition edge cases**: Local Faster-Whisper `base` uses a configurable general software-walkthrough `WHISPER_INITIAL_PROMPT` vocabulary hint (which fixed `"Cipypline"` → `"CI pipeline"` on the demo recording without upgrading the model). Uncommon or coined product names may still benefit from human-in-the-loop review or a larger Whisper model (`small`/`medium`).
- **Upload validation**: Extension, normalized MIME type, size limit, and empty (`0`-byte) MP4 files are rejected immediately with `422`. Corrupt non-empty MP4 payloads are rejected later by `ffprobe`/pipeline processing (preserved intentionally for existing synthetic upload tests).
- **Frontend dependency audit**: Upgraded `next` and `eslint-config-next` to `15.5.31` and ran non-breaking `npm audit fix` (reduced from 15 → **5 vulnerabilities: 3 moderate, 2 high, 0 critical**; `react` and `react-dom` `18.3.1` have zero advisories). Remaining findings are transitive:
  - `brace-expansion <=1.1.20` (high, dev/glob ReDoS/DoS pinned inside ESLint's dependency tree).
  - `postcss <=8.5.22` bundled inside `next/node_modules/postcss` (high, build-time CSS stringify XSS / `sourceMappingURL` `.map` disclosure) — fixing requires a breaking upgrade to `next@16.5.3` (not forced).
  - `postcss-selector-parser <=6.1.5` inside `@tailwindcss/typography` (moderate, build-time selector parsing ReDoS).
- **Rate limiter scope**: `InMemoryRateLimiter` is bounded and proxy-safe, but scoped to a single server process.
- **Unverified deployment environments**: PostgreSQL 16, Docker Compose, Redis, and Qdrant were not executed locally (tools unavailable on the Windows development host).
