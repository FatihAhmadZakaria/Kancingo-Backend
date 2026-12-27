# Kancingo Backend

Serverless-compatible **FastAPI** backend complementing the **offline-first Kancingo Android digital wellbeing application**, deployed in production on **Vercel (Singapore `sin1`)** with **Neon Serverless PostgreSQL 16 (AWS Singapore `aws-ap-southeast-1`)**.

- **Production Base URL**: `https://kancingo-backend.vercel.app`
- **Architecture Reference**: [`docs/APPLICATION_DOCUMENTATION.md`](docs/APPLICATION_DOCUMENTATION.md)
- **Firebase Setup Guide**: [`docs/FIREBASE_SETUP.md`](docs/FIREBASE_SETUP.md)

---

## 1. Overview & Offline-First Philosophy

Kancingo's Android app uses **Room SQLite** as its local source of truth so all core features (App Locker, Global Time Bank, daily reset, 24-hour cooldowns, Global Progression Levels 1–10, punishments, Emergency Unlock, local statistics, and Guest Mode) work **100% offline without contacting the backend**.

This backend serves as the lightweight, stateless cloud complement providing:

- **Firebase-authenticated user identity** (`Email/Password` & `Google Sign-In` via Firebase Admin SDK)
- **Idempotent offline-first cloud synchronization, backup, and cross-device restoration** (`/api/v1/sync/push`, `/api/v1/sync/pull`)
- **Non-destructive Guest Mode data migration** (`/api/v1/sync/guest-migration`)
- **AI-assisted permission verification** with strictly **ephemeral in-memory image processing** (zero persistent image storage; `evidence_retention_days = 0`)
- **Advisory Behavioral Insights** from strictly aggregated, non-PII behavioral summaries (`/api/v1/ai/behavioral-insight`)

---

## 2. Technology Stack

- **Backend**: Python `3.12` (`.python-version`), FastAPI, Uvicorn (local dev), Pydantic v2, `pydantic-settings`
- **Cloud Database**: Neon Serverless PostgreSQL 16 (`aws-ap-southeast-1`), SQLAlchemy 2.0 Async, `asyncpg`, Alembic (`migrations/`)
- **Serverless Hosting**: Vercel (`framework: "fastapi"`, `api/index.py`, `vercel.json`, `sin1` Singapore region)
- **Authentication**: Firebase Admin SDK (`firebase-admin`)
- **AI & Ephemeral Imaging**: Async `httpx` (Google Gemini & DeepSeek REST APIs), Pillow (magic-byte, dimension, decompression-bomb checks, and in-memory EXIF stripping)
- **Testing**: `pytest`, `pytest-asyncio`, `aiosqlite` (`requirements-dev.txt`)

---

## 3. Project Structure

```text
Kancingo-Backend/
├── api/
│   └── index.py                       # Vercel Serverless ASGI entry point
├── app/
│   ├── main.py                        # FastAPI factory & serverless lifespan
│   ├── api/
│   │   ├── dependencies.py            # Auth, DB, AI provider, and service dependencies
│   │   └── v1/
│   │       ├── router.py              # Aggregates /api/v1 routes
│   │       └── endpoints/             # health.py, users.py, sync.py, permissions.py, ai.py
│   ├── auth/firebase.py               # Firebase Admin SDK (Vercel env vars + local JSON)
│   ├── core/                          # config.py, exceptions.py, logging.py, security.py
│   ├── db/                            # base.py, session.py (NullPool + Postgres URL normalizer)
│   ├── models/                        # User, Sync models, PermissionRequest, AIUsageLog
│   ├── schemas/                       # Pydantic v2 DTOs
│   ├── repositories/                  # User-scoped async SQLAlchemy repositories
│   ├── services/                      # SyncService, PermissionService, AIService
│   ├── policies/                      # PermissionPolicy & Kancingo progression/Time Bank rules
│   └── ai/                            # factory.py, image_processor.py, prompts/, providers/
├── migrations/                        # Non-destructive Alembic async migrations
├── docs/                              # APPLICATION_DOCUMENTATION.md, FIREBASE_SETUP.md
├── tests/                             # 30 automated Pytest tests (mocked Firebase & AI)
├── .python-version                    # Pins Python 3.12 on Vercel
├── vercel.json                        # Native FastAPI maxDuration config
├── requirements.txt                   # Production dependencies (Vercel)
├── requirements-dev.txt               # Local development & test dependencies
├── alembic.ini
├── pytest.ini
└── .env.example
```

---

## 4. Local Development Setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements-dev.txt
Copy-Item .env.example .env
```

Edit `.env` with your local `DATABASE_URL` (PostgreSQL or `sqlite+aiosqlite:///./kancingo_dev.db`), Firebase credentials, and optional AI keys.

### Run Database Migrations

> **Neon Best Practice**: Always run Alembic migrations against the **direct (non-pooled)** Neon connection string (hostname without `-pooler`), while keeping the **pooled (`-pooler`)** connection string for Vercel serverless runtime traffic.

```powershell
# Apply all migrations
.\.venv\Scripts\alembic.exe upgrade head

# Check current migration head
.\.venv\Scripts\alembic.exe current

# Generate a new migration after model changes
.\.venv\Scripts\alembic.exe revision --autogenerate -m "describe_change"
```

### Start Local Development Server

```powershell
.\.venv\Scripts\uvicorn.exe app.main:app --reload --host 0.0.0.0 --port 8000
```

In `APP_ENV=development`, OpenAPI docs are available at `http://localhost:8000/docs` and `/redoc`. In `APP_ENV=production`, `/docs`, `/redoc`, and `/openapi.json` are automatically disabled (`404`).

### Run Automated Tests

Tests use an isolated in-memory async SQLite database with mocked Firebase Auth and mocked AI providers (no production credentials or real AI calls required):

```powershell
.\.venv\Scripts\pytest.exe -v
```

---

## 5. Configuration & Environment Variables

See [`.env.example`](.env.example) for all keys. Core production variables configured on Vercel:

| Variable | Required (Prod) | Description |
| --- | --- | --- |
| `APP_ENV` | Yes | `production` (disables Swagger, enforces strict startup guards) |
| `DEBUG` | Yes | `false` |
| `SECRET_KEY` | Yes | Random secret (`>= 32` characters) |
| `DATABASE_URL` | Yes | Neon **pooled (`-pooler`)** PostgreSQL URL (`?sslmode=require`) |
| `FIREBASE_PROJECT_ID` | Yes | Firebase project ID (`kancingo`) |
| `FIREBASE_CLIENT_EMAIL` | Yes | Firebase service account email |
| `FIREBASE_PRIVATE_KEY` | Yes | Service account PEM key (multiline or `\n`-escaped) |
| `FIREBASE_CHECK_REVOKED` | Recommended | `true` in production |
| `CORS_ORIGINS` | Yes | Allowed HTTPS origins (comma-separated; `*` forbidden in production) |
| `AI_PROVIDER` | Optional | Primary multimodal provider (`gemini`) |
| `AI_INSIGHT_PROVIDER` | Optional | Text provider for Behavioral Insights (`deepseek` or `gemini`) |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | For Gemini AI | Google AI Studio key (`AIzaSy...`) & multimodal model (`gemini-2.5-flash`) |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_MODEL` | For DeepSeek | DeepSeek API key & model (`deepseek-chat`, `DEEPSEEK_SUPPORTS_VISION=false`) |
| `MAX_IMAGE_UPLOAD_MB` | Optional | Temporary upload limit in MB (default `4.0`, safely under Vercel's 4.5 MB ceiling) |

---

## 6. API Endpoints

All JSON responses follow a uniform envelope (`success`, `data`, `message` on success; `success: false`, `error: { code, message, details? }` on error).

| Method | Endpoint | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/health/live` | Public | Liveness probe (also at `/api/v1/health`) |
| `GET` | `/health/ready` | Public | Neon PostgreSQL readiness probe; unaffected by optional AI provider outages (also at `/api/v1/health/ready`) |
| `GET` | `/api/v1/users/me` | Bearer | Backend user reference & active `policy_limits` (`evidence_retention_days: 0`) |
| `POST` | `/api/v1/sync/push` | Bearer | Idempotent offline batch upload (`operation_id`, preferences, locker/Time Bank, controlled apps & tombstones, daily usage, immutable behavioral events) |
| `GET` | `/api/v1/sync/pull` | Bearer | Full cross-device restore (`?since_revision=0`) or incremental delta sync (`?since_revision=<cursor>`) |
| `POST` | `/api/v1/sync/guest-migration` | Bearer | Safe Guest Mode migration (`detect_conflict_only`, `merge_non_destructive`, `keep_existing_cloud`) |
| `POST` | `/api/v1/permissions/verify` | Bearer | Ephemeral in-memory AI photo verification (legacy alias: `POST /api/v1/exceptions`) |
| `GET` | `/api/v1/permissions` | Bearer | Paginated permission decision metadata history (legacy alias: `GET /api/v1/exceptions`) |
| `GET` | `/api/v1/permissions/{request_id}` | Bearer | Single permission metadata record (legacy alias: `GET /api/v1/exceptions/{request_id}`) |
| `DELETE` | `/api/v1/permissions/{request_id}` | Bearer | Delete metadata record if not processing (legacy alias: `DELETE /api/v1/exceptions/{request_id}`) |
| `GET` | `/api/v1/ai/status` | Bearer | Non-sensitive active AI provider, model, `supports_vision`, and policy caps |
| `GET` | `/api/v1/ai/usage` | Bearer | Paginated AI usage logs for the authenticated user |
| `POST` | `/api/v1/ai/behavioral-insight` | Bearer | Advisory behavioral insights from aggregated non-PII metrics |

---

## 7. Ephemeral Image Privacy Policy

- Permission images are validated, EXIF/GPS-stripped, and processed **strictly in memory** via `TemporaryImageProcessor`.
- Temporary image buffers (`EphemeralImage`) are deterministically zeroed and released inside a `finally` block on both success and failure.
- **No image bytes, Base64 payloads, or files are ever stored** in PostgreSQL, disk, Firebase Storage, S3, or Vercel Blob.
- Original photos remain untouched in the user's Android gallery.

---

## 8. Updating & Deploying to Vercel

Production deployment runs on Vercel (`kancingo-backend`, `https://kancingo-backend.vercel.app`) using native FastAPI detection (`framework: "fastapi"`), `.python-version` (`3.12`), and [`vercel.json`](vercel.json) (no custom path rewrites required).

1. **Apply any new Alembic migrations first** using Neon's **direct** connection URL (`alembic upgrade head`).
2. **Push updates to GitHub (`main`)**:
   ```powershell
   git add -A
   git commit -m "Describe backend update"
   git push origin main
   ```
3. **Automatic or Manual Deploy**:
   - Once the GitHub repository is linked in **Vercel Dashboard → Project Settings → Git**, every push to `main` deploys automatically.
   - Verify after deployment:
     ```powershell
     curl https://kancingo-backend.vercel.app/health/live
     curl https://kancingo-backend.vercel.app/health/ready
     ```

---

## 9. Current Production Status & Known Limitations

- **Verified Live (2026-12-27)**: `https://kancingo-backend.vercel.app` is live in Singapore (`sin1`), connected to Neon PostgreSQL 16 (`aws-ap-southeast-1`, revision `20261227_0002`), and verified end-to-end with `Kancingo-Mobile` (`GET /api/v1/users/me` returning `evidence_retention_days: 0` and persisting Firebase users in Neon).
- **AI Keys**: `GEMINI_API_KEY` (Google AI Studio `AIzaSy...`) and optional `DEEPSEEK_API_KEY` must be configured in Vercel Environment Variables before testing live `POST /api/v1/permissions/verify` or `POST /api/v1/ai/behavioral-insight`.
- **Vercel Payload Ceiling**: Vercel enforces a 4.5 MB request body limit; Android should compress temporary permission photo copies to `<= 4.0 MB` before uploading.
- **Android Client Wiring**: `Kancingo-Mobile` is connected live to `GET /api/v1/users/me`; connecting `DeferredBackendSyncTransport` (`/api/v1/sync/*`) and `PendingBackendAiVerificationDataSource` (`/api/v1/permissions/verify`) is the next planned step in the Android repository.
