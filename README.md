# Kancingo Backend

Serverless-compatible FastAPI backend complementing the **offline-first Kancingo Android digital wellbeing application**.

Kancingo's Android app owns core offline functionality locally in Room (app locking, global Time Bank, daily usage tracking, focus streaks, behavioral progression Levels 1–10, punishments, and Guest Mode). This backend acts as the optional, lightweight cloud layer for:

- **Firebase-authenticated user identity** (Email/Password & Google Sign-In via Firebase ID Tokens)
- **Idempotent offline-first cloud synchronization, backup, and cross-device restoration**
- **Guest-to-authenticated account data migration** with non-destructive conflict handling
- **AI-assisted permission verification** with strictly **ephemeral in-memory image processing** (zero persistent image storage)
- **AI-assisted Behavioral Insights** (advisory only, operating on strictly aggregated non-PII summaries)

Designed to deploy directly to **Vercel Serverless Functions** with a cloud PostgreSQL database (Neon / Supabase) and zero requirement for a continuously running VPS.

---

## 1. Architecture Overview

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                Kancingo Android App (Offline-First / Room)              │
│  • Local App Locker (Light, Medium/Balanced, High/Intensive, Custom)    │
│  • Single Global Time Bank (max 1 daily allocation stacking cap)        │
│  • Global Progression (Levels 1–10: Bronze → Diamond) & Punishments     │
│  • Guest Mode works 100% offline without contacting backend             │
│  • Original gallery photos stay untouched on device                     │
└───────────────┬─────────────────────────────────────────┬───────────────┘
                │ Auth (Email / Google)                   │ HTTPS (Bearer Firebase ID Token)
                ▼                                         ▼
┌───────────────────────────────┐        ┌────────────────────────────────┐
│   Firebase Authentication     │        │  Vercel Serverless (FastAPI)   │
│ • Issues signed ID Tokens     │◄───────│ • api/index.py -> app.main:app │
│ • Authoritative identity      │ Verify │ • Stateless / NullPool DB      │
└───────────────────────────────┘        │ • Sync Engine (idempotent)     │
                                         │ • In-Memory Image Sanitizer    │
                                         │ • Deterministic Policy Engine  │
                                         │ • Swappable AI Providers       │
                                         └───────┬────────────────┬───────┘
                                                 │                │
                                                 ▼                ▼
                                       ┌──────────────────┐ ┌─────────────────────┐
                                       │ Cloud PostgreSQL │ │ External AI APIs    │
                                       │ • users          │ │ • Gemini (Vision +  │
                                       │ • sync tables    │ │   Text Insights)    │
                                       │ • permission     │ │ • DeepSeek (Text    │
                                       │   metadata ONLY  │ │   Insights / opt.   │
                                       │ • ai_usage_logs  │ │   Vision)           │
                                       └──────────────────┘ └─────────────────────┘
```

### Core Security & Privacy Invariants
- **Offline-first Android**: App locking and Time Bank never require real-time API calls.
- **Zero persistent image storage**: Permission photos are validated, EXIF-stripped, and processed **strictly in memory**, then wiped immediately in a `finally` block. Images are never stored in PostgreSQL, disk, S3, Firebase Storage, or Vercel Blob.
- **Advisory AI only**: AI providers return structured JSON recommendations; deterministic backend rules (`PermissionPolicy`) and Android local validation enforce all caps and quotas. AI outages never auto-approve permissions and never block backend readiness.
- **Zero client-UID trust**: User identity is always extracted from verified Firebase ID Tokens.

---

## 2. Technology Stack

- **Runtime & Web**: Python 3.12+, FastAPI, Uvicorn (local dev) / Vercel Python ASGI runtime (production)
- **Database & Migrations**: PostgreSQL (Neon / Supabase in production), SQLAlchemy 2.0 (async `asyncpg`), Alembic (`migrations/`)
- **Validation & Settings**: Pydantic v2, `pydantic-settings`
- **Identity**: Firebase Admin SDK (`firebase-admin`)
- **AI & Image Processing**: Async `httpx` (Google Gemini & DeepSeek REST APIs), Pillow (magic-byte verification, dimension & decompression bomb limits, EXIF stripping)
- **Testing**: `pytest`, `pytest-asyncio`, `aiosqlite` (in `requirements-dev.txt`)

---

## 3. Final Project Structure

```text
Kancingo-Backend/
├── api/
│   └── index.py                       # Vercel Serverless ASGI entry point
├── app/
│   ├── main.py                        # FastAPI app factory & serverless lifespan
│   ├── api/
│   │   ├── dependencies.py            # Auth, DB, AI provider, and service dependencies
│   │   └── v1/
│   │       ├── router.py              # Versioned /api/v1 router
│   │       └── endpoints/
│   │           ├── health.py          # /health/live, /health/ready + /api/v1/health/*
│   │           ├── users.py           # GET /api/v1/users/me (Android compatible)
│   │           ├── sync.py            # /api/v1/sync/push, /pull, /guest-migration
│   │           ├── permissions.py     # /api/v1/permissions/* (+ legacy /exceptions/*)
│   │           └── ai.py              # /api/v1/ai/status, /usage, /behavioral-insight
│   ├── core/
│   │   ├── config.py                  # Typed environment settings & startup guards
│   │   ├── exceptions.py              # Standardized JSON error handlers
│   │   ├── logging.py                 # Single-line JSON logger with secret/image redaction
│   │   └── security.py                # X-Request-ID, security headers, timeout middleware
│   ├── auth/
│   │   └── firebase.py                # Firebase Admin SDK (Vercel env vars + local JSON)
│   ├── db/
│   │   ├── base.py                    # SQLAlchemy 2.0 Base, naming convention, UTC timestamps
│   │   └── session.py                 # Serverless NullPool + cloud Postgres URL normalization
│   ├── models/                        # User, UserSyncState, ControlledApp, DailyUsageRecord,
│   │                                  # BehavioralEvent, SyncOperation, PermissionRequest, AIUsageLog
│   ├── schemas/                       # Typed Pydantic v2 request/response DTOs
│   ├── repositories/                  # User-scoped async SQLAlchemy repositories
│   ├── services/                      # SyncService, PermissionService, AIService
│   ├── policies/                      # PermissionPolicy & Kancingo progression/Time Bank rules
│   └── ai/
│       ├── factory.py                 # Provider selection (no silent image fallback)
│       ├── image_processor.py         # Strictly in-memory image validation & EXIF stripping
│       ├── prompts/                   # Permission & behavioral insight prompt templates
│       └── providers/                 # BaseAIProvider, GeminiAIProvider, DeepSeekAIProvider
├── migrations/                        # Non-destructive Alembic async migrations
├── docs/                              # Architecture, Firebase setup, and integration reports
├── tests/                             # Automated Pytest suite (mocked Firebase & AI)
├── alembic.ini
├── pytest.ini
├── requirements.txt                   # Production dependencies (Vercel)
├── requirements-dev.txt               # Local development & testing dependencies
├── vercel.json                        # Vercel serverless routing & maxDuration config
└── .env.example
```

---

## 4. Local Development Setup (Windows PowerShell)

### Prerequisites
- Python 3.12+
- PostgreSQL 16+ (or SQLite async via `aiosqlite` for lightweight local testing)

### Installation

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements-dev.txt
Copy-Item .env.example .env
```

Edit `.env` with your local `DATABASE_URL`, Firebase credentials, and optional AI API keys.

### Run Database Migrations

```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

Useful Alembic commands:
```powershell
# Check current revision
.\.venv\Scripts\alembic.exe current

# Create a new migration after model edits
.\.venv\Scripts\alembic.exe revision --autogenerate -m "describe_change"

# Rollback one revision
.\.venv\Scripts\alembic.exe downgrade -1
```

### Start the Local FastAPI Server

```powershell
.\.venv\Scripts\uvicorn.exe app.main:app --reload --host 0.0.0.0 --port 8000
```

In `APP_ENV=development`, OpenAPI docs are available at:
- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

In `APP_ENV=production`, `/docs`, `/redoc`, and `/openapi.json` are automatically disabled.

### Run Automated Tests

Tests use an isolated in-memory async SQLite database with mocked Firebase Auth and mocked AI providers (no real credentials or network calls required):

```powershell
.\.venv\Scripts\pytest.exe -v
```

---

## 5. Configuration & Environment Variables

See [`.env.example`](.env.example) for the complete list. Key variables:

| Variable | Required (Prod) | Description |
| --- | --- | --- |
| `APP_ENV` | Yes | `development`, `staging`, `production`, or `test` |
| `DEBUG` | Yes (`false`) | Must be `false` in production |
| `SECRET_KEY` | Yes | Random secret (`>= 32` chars in production) |
| `DATABASE_URL` | Yes | Cloud PostgreSQL URL (`postgres://`, `postgresql://`, or `postgresql+asyncpg://`; `?sslmode=require` & PgBouncer poolers are handled automatically) |
| `FIREBASE_PROJECT_ID` | Yes* | Firebase project ID (recommended for Vercel) |
| `FIREBASE_CLIENT_EMAIL` | Yes* | Firebase service account email |
| `FIREBASE_PRIVATE_KEY` | Yes* | Service account PEM private key (escaped `\n` supported automatically) |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | Alt* | Alternative single env var containing the full service account JSON |
| `FIREBASE_SERVICE_ACCOUNT_PATH` | Local | Local JSON file fallback (never commit to Git) |
| `FIREBASE_CHECK_REVOKED` | Optional | Set `true` in production to reject revoked Firebase tokens |
| `AI_PROVIDER` | Optional | Primary provider for multimodal permission verification (`gemini` recommended) |
| `AI_INSIGHT_PROVIDER` | Optional | Provider for text Behavioral Insights (`deepseek` or `gemini`; defaults to `AI_PROVIDER`) |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | For Gemini | Google AI Studio key & multimodal model (e.g. `gemini-2.5-flash`) |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_MODEL` | For DeepSeek | DeepSeek API key & model (e.g. `deepseek-chat`, `DEEPSEEK_SUPPORTS_VISION=false`) |
| `MAX_IMAGE_UPLOAD_MB` | Optional | Max temporary image upload size in MB (default `4.0` to stay under Vercel's 4.5 MB body limit) |
| `CORS_ORIGINS` | Yes | Comma-separated allowed origins (wildcard `*` rejected in production) |

\*In production, configure either the 3 `FIREBASE_*` variables, `FIREBASE_SERVICE_ACCOUNT_JSON`, or `FIREBASE_SERVICE_ACCOUNT_PATH`. See [`docs/FIREBASE_SETUP.md`](docs/FIREBASE_SETUP.md) for details.

---

## 6. API Endpoint Documentation

All responses follow a consistent JSON envelope:
- **Success**: `{"success": true, "data": { ... }, "message": "..."}`
- **Error**: `{"success": false, "error": {"code": "...", "message": "...", "details": ...}}`

### Health Probes
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/health/live` | Public | Application liveness check (also available at `/api/v1/health`) |
| `GET` | `/health/ready` | Public | Database readiness check; does not fail when optional AI providers are unavailable (also at `/api/v1/health/ready`) |

### Authenticated User Identity
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/api/v1/users/me` | Bearer | Returns backend user reference & active `policy_limits` (100% compatible with Android `UserMeDto`) |

### Offline-First Cloud Synchronization
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `POST` | `/api/v1/sync/push` | Bearer | Idempotent upload of local preferences, locker/Time Bank snapshot, controlled apps (including deletion tombstones), daily usage, and immutable behavioral events |
| `GET` | `/api/v1/sync/pull` | Bearer | Download initial full backup (`?since_revision=0`) or incremental delta (`?since_revision=<cursor>`) |
| `POST` | `/api/v1/sync/guest-migration` | Bearer | Safely migrate offline Guest Mode progress into an authenticated account (`detect_conflict_only`, `merge_non_destructive`, `keep_existing_cloud`) |

### AI Permission Verification & Insights
| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `POST` | `/api/v1/permissions/verify` | Bearer | Verify unlock request with temporary photo (`multipart/form-data`); returns policy-validated decision without storing the image. Legacy alias: `POST /api/v1/exceptions` |
| `GET` | `/api/v1/permissions` | Bearer | Paginated permission decision metadata history (legacy alias: `GET /api/v1/exceptions`) |
| `GET` | `/api/v1/permissions/{request_id}` | Bearer | Single permission decision metadata record (legacy alias: `GET /api/v1/exceptions/{request_id}`) |
| `DELETE` | `/api/v1/permissions/{request_id}` | Bearer | Delete permission metadata record if not processing (legacy alias: `DELETE /api/v1/exceptions/{request_id}`) |
| `GET` | `/api/v1/ai/status` | Bearer | Non-sensitive active AI provider, model, vision capability, and policy caps |
| `GET` | `/api/v1/ai/usage` | Bearer | Paginated AI token/status audit logs for the authenticated user |
| `POST` | `/api/v1/ai/behavioral-insight` | Bearer | Advisory behavioral insights from aggregated non-PII summaries (never alters level, quota, punishment, or Time Bank) |

---

## 7. Synchronization & Conflict Resolution Workflow

1. **Local First**: Android writes all mutations to Room immediately with stable client IDs (`operation_id`, `client_event_id`, `package_name`, `date_key`).
2. **Idempotent Push (`POST /api/v1/sync/push`)**:
   - Retries with the same `operation_id` replay the recorded response (`idempotent_replay: true`) without duplicating side effects.
   - **Preferences & Locker/Time Bank**: Version-based conflict checks reject stale offline writes into `conflicts[]` instead of overwriting newer cloud state; repeated same-day Time Bank syncs never inflate daily allowance or erase used minutes; changing `protection_mode` never resets Global Level (`1–10`).
   - **Controlled Apps**: Upserted per `package_name` with `is_deleted` tombstones so deletions sync reliably across devices.
   - **Immutable Behavioral Events**: Keyed by `(user_id, client_event_id)` so punishments, weekly level advancements, and Emergency Unlocks are never applied twice. Level demotion never increases the user's daily quota.
3. **Pull (`GET /api/v1/sync/pull?since_revision=<cursor>`)**:
   - Uses a monotonic server-generated `sync_revision` cursor (never relying solely on Android device clocks).
   - `since_revision=0` performs full cross-device restoration; `since_revision > 0` returns only changed records.

---

## 8. AI Permission Verification & Image Privacy Policy

1. Android picks a photo from the gallery and sends a **temporary copy** to `POST /api/v1/permissions/verify`.
2. Backend streams the upload in memory, verifying:
   - Upload size (`<= MAX_IMAGE_UPLOAD_MB`, default `4.0 MB`)
   - Binary magic bytes (`JPEG`, `PNG`, `WEBP`) and Pillow integrity
   - Image dimensions (`<= 4096x4096`) and pixel count (`<= 16 MP` decompression bomb guard)
   - Complete EXIF/GPS/XMP/IPTC metadata stripping
3. Backend verifies the active AI provider explicitly supports vision (`supports_vision=True`); non-vision models (such as default `deepseek-chat`) return `503 AI_VISION_NOT_SUPPORTED` and never silently reroute images to another provider.
4. Backend validates the structured AI JSON recommendation against deterministic `PermissionPolicy` rules (PostgreSQL-backed hourly/daily quotas, confidence threshold, blocking `risk_flags`, and `POLICY_MAX_APPROVED_MINUTES` cap).
5. In a guaranteed `finally` block (on both success and exception), the temporary in-memory byte buffer is zeroed and released. **No image is ever persisted anywhere on the server.** Only structured decision metadata is stored in `exception_requests`.

---

## 9. Deploying to Vercel

1. **Provision a Cloud PostgreSQL Database**: Create a PostgreSQL database on [Neon](https://neon.tech) or [Supabase](https://supabase.com) and copy the pooled connection string (`?sslmode=require`).
2. **Apply Alembic Migrations** against the production database from your machine:
   ```powershell
   $env:DATABASE_URL="postgresql+asyncpg://<user>:<pass>@<host>/<db>?sslmode=require"
   .\.venv\Scripts\alembic.exe upgrade head
   ```
3. **Import Repository into Vercel**:
   - Connect `Kancingo-Backend` in Vercel Dashboard (uses [`vercel.json`](vercel.json) and [`api/index.py`](api/index.py) automatically).
4. **Configure Environment Variables** in Vercel Project Settings:
   - `APP_ENV=production`
   - `DEBUG=false`
   - `SECRET_KEY=<random 32+ char secret>`
   - `DATABASE_URL=<pooled cloud PostgreSQL URL>`
   - `FIREBASE_PROJECT_ID=<your project id>`
   - `FIREBASE_CLIENT_EMAIL=<your service account email>`
   - `FIREBASE_PRIVATE_KEY=<your PEM key with \n escapes>`
   - `FIREBASE_CHECK_REVOKED=true`
   - `CORS_ORIGINS=<your allowed HTTPS origin(s)>`
   - `AI_PROVIDER=gemini`, `GEMINI_API_KEY=<your key>`, `GEMINI_MODEL=gemini-2.5-flash`
   - *(Optional)* `AI_INSIGHT_PROVIDER=deepseek`, `DEEPSEEK_API_KEY=<your key>`
5. **Deploy & Verify**:
   ```powershell
   curl https://<your-project>.vercel.app/health/live
   curl https://<your-project>.vercel.app/health/ready
   ```

---

## 10. Known Limitations & Future Plans

- **Vercel Payload Limit**: Vercel Serverless Functions enforce a 4.5 MB request body ceiling; `MAX_IMAGE_UPLOAD_MB` defaults to `4.0` MB (Android should compress temporary photo copies before upload).
- **Android Sync Transport Integration**: Android currently uses `GET /api/v1/users/me` with `DeferredBackendSyncTransport` and `PendingBackendAiVerificationDataSource` placeholders; wiring Android's Retrofit client to the new `/api/v1/sync/*` and `/api/v1/permissions/verify` endpoints is the next step in the Android repository.
- **Premium Entitlements**: `PolicyLimits` and `POST /api/v1/ai/behavioral-insight` are architected for future Google Play Billing / subscription entitlement validation without breaking existing contracts.
