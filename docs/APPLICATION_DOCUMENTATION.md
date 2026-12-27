# Dokumentasi Teknis & Arsitektur Kancingo Backend (v2.0.0)

Dokumen ini merupakan referensi teknis resmi untuk sistem **Kancingo Backend** setelah refaktorisasi **Offline-First Android** dan deployment produksi serverless di **Vercel (Singapore `sin1`)** + **Neon PostgreSQL 16 (Singapore `aws-ap-southeast-1`)**.

---

## Daftar Isi

1. [Gambaran Umum & Peran Backend](#1-gambaran-umum--peran-backend)
2. [Arsitektur Sistem Produksi](#2-arsitektur-sistem-produksi)
3. [Tumpukan Teknologi (Technology Stack)](#3-tumpukan-teknologi-technology-stack)
4. [Struktur Proyek Backend](#4-struktur-proyek-backend)
5. [Skema Basis Data & Migrasi Alembic](#5-skema-basis-data--migrasi-alembic)
6. [Arsitektur Sinkronisasi Offline-First & Guest Migration](#6-arsitektur-sinkronisasi-offline-first--guest-migration)
7. [Verifikasi Izin AI & Kebijakan Privasi Gambar (Zero Persistent Storage)](#7-verifikasi-izin-ai--kebijakan-privasi-gambar-zero-persistent-storage)
8. [Behavioral Insight (Advisory AI)](#8-behavioral-insight-advisory-ai)
9. [Spesifikasi Kontrak REST API](#9-spesifikasi-kontrak-rest-api)
10. [Status Integrasi Android & Produksi Live](#10-status-integrasi-android--produksi-live)

---

## 1. Gambaran Umum & Peran Backend

**Kancingo** adalah aplikasi *digital wellbeing* Android yang membantu pengguna mengurangi penggunaan media sosial berlebih melalui penguncian aplikasi (*App Locker*), satu **Global Time Bank**, pemantauan perilaku harian, *focus streak*, progresi **Global Level 1–10 (`Bronze` → `Diamond`)**, dan verifikasi izin berbantuan AI.

Aplikasi Android Kancingo menerapkan arsitektur **Offline-First** dengan **Room SQLite** sebagai sumber kebenaran utama (*single source of truth*) di perangkat. Karena itu, backend **bukan ketergantungan wajib** untuk fitur inti harian:

| Domain | Sumber Kebenaran | Peran |
| --- | --- | --- |
| **App Locker, Global Time Bank, Reset Harian, Cooldown 24 Jam, Level 1–10, Hukuman, Emergency Unlock, Statistik Lokal, Guest Mode** | **Android Room DB (Lokal)** | Berjalan 100% offline tanpa internet maupun panggilan API real-time. |
| **Identitas Pengguna (Email/Password & Google Sign-In)** | **Firebase Authentication** | Mengelola kredensial, login, reset password, dan menerbitkan **Firebase ID Token** (JWT). |
| **Sinkronisasi Cloud, Backup Lintas Perangkat, Migrasi Guest, Verifikasi Izin AI, & Behavioral Insight** | **Kancingo Backend (Vercel FastAPI + Neon PostgreSQL 16)** | Memverifikasi Firebase ID Token, menyinkronkan perubahan lokal secara idempoten, memproses foto bukti sementara di memori, dan mencatat audit penggunaan AI. |

---

## 2. Arsitektur Sistem Produksi

```mermaid
flowchart TB
    subgraph Android["Aplikasi Android (Kancingo-Mobile — Offline-First)"]
        UI["Jetpack Compose UI\n(Auth, Home, App Locker, Stats, Settings)"]
        Room[("Room SQLite Lokal\n(Single Source of Truth + SyncOutbox)")]
        WM["WorkManager\n(Offline Reconciliation & Connected Sync)"]
        UI --> Room
        WM --> Room
    end

    subgraph Firebase["Google Firebase"]
        FBAuth["Firebase Authentication\n(Email/Password & Google Sign-In)"]
    end

    subgraph Vercel["Vercel Serverless — Region Singapore (sin1)"]
        FastAPI["FastAPI v2.0.0 (Python 3.12)\napi/index.py → app/main.py\n(Stateless, NullPool, maxDuration 60s)"]
        ImgProc["TemporaryImageProcessor\n(Validasi & Hapus EXIF di Memori,\nRelease Otomatis di finally)"]
        SyncEng["SyncService & Progression Rules\n(Monotonic Revision, Idempotent Ledger)"]
        Policy["PermissionPolicy\n(Kuota DB Jam/Hari, Risk Flags, Hard Cap)"]
        AIAdapter["Swappable AI Adapter\n(Capability Guard: supports_vision)"]

        FastAPI --> SyncEng
        FastAPI --> ImgProc
        FastAPI --> Policy
        FastAPI --> AIAdapter
    end

    subgraph Neon["Neon Serverless PostgreSQL 16 — AWS Singapore (aws-ap-southeast-1)"]
        Pooler["PgBouncer Pooled Endpoint (-pooler)\n(Runtime Query Serverless)"]
        Direct["Direct Endpoint (Non-Pooler)\n(Migrasi Alembic)"]
        DB[("Database: kancingo\n(10 Tabel — Alembic 20261227_0002)")]
        Pooler --> DB
        Direct --> DB
    end

    subgraph ExternalAI["Layanan AI Eksternal"]
        Gemini["Google Gemini API\n(Multimodal Vision + Text Insight)"]
        DeepSeek["DeepSeek API\n(Text Behavioral Insight / Optional Vision)"]
    end

    Android -- "1. Login & Ambil Firebase ID Token" --> FBAuth
    Android -- "2. HTTPS + Authorization: Bearer <ID_TOKEN>" --> FastAPI
    FastAPI -- "3. Verifikasi JWT & Cek Revokasi\n(Firebase Admin SDK)" --> FBAuth
    SyncEng --> Pooler
    Policy --> Pooler
    AIAdapter --> Gemini
    AIAdapter --> DeepSeek
```

---

## 3. Tumpukan Teknologi (Technology Stack)

### Backend (`Kancingo-Backend`)
- **Runtime & Framework**: Python `3.12` (dipin via `.python-version`), **FastAPI** (ASGI async), **Uvicorn** (pengembangan lokal).
- **Platform Deployment**: **Vercel Serverless Functions** (`framework: "fastapi"`, region `sin1` Singapore, `maxDuration: 60` detik).
- **Database Cloud**: **Neon Serverless PostgreSQL 16** (`aws-ap-southeast-1` Singapore) dengan *auto scale-to-zero* dan *PgBouncer connection pooling*.
- **ORM & Migrasi**: **SQLAlchemy 2.0 (Async)** + driver **`asyncpg`** (`NullPool` otomatis di Vercel, `statement_cache_size=0` untuk kompatibilitas PgBouncer) + **Alembic**.
- **Validasi & Konfigurasi**: **Pydantic v2** & **`pydantic-settings`** (dengan *production startup guards*).
- **Autentikasi**: **Firebase Admin SDK** (`firebase-admin`) dengan dukungan environment variable Vercel (`FIREBASE_PROJECT_ID`, `FIREBASE_CLIENT_EMAIL`, `FIREBASE_PRIVATE_KEY` multiline) dan *fallback* file JSON lokal.
- **AI & Pemrosesan Gambar**: **`httpx`** (async REST client untuk **Google Gemini** & **DeepSeek**) + **Pillow** (verifikasi *magic bytes*, dimensi, perlindungan *decompression bomb*, penghapusan EXIF di memori).
- **Pengujian Otomatis**: **Pytest**, **`pytest-asyncio`**, dan **`aiosqlite`** (dipisahkan di `requirements-dev.txt` agar bundle produksi Vercel tetap ramping).

### Mobile (`Kancingo-Mobile` — Referensi Integrasi)
- **Kotlin + Jetpack Compose (Material 3)**, **Room SQLite** (offline persistence), **WorkManager** (rekonsiliasi offline & sync terjadwal), **Firebase Auth Android SDK**, **AndroidX Credential Manager** (Google Sign-In), serta **Retrofit 2 + OkHttp 4 + Gson**.

---

## 4. Struktur Proyek Backend

```text
Kancingo-Backend/
├── api/
│   └── index.py                       # ASGI entrypoint Vercel mengekspor `app`
├── app/
│   ├── main.py                        # FastAPI factory, CORS, SecurityMiddleware, lifespan serverless
│   ├── api/
│   │   ├── dependencies.py            # Dependency injection: auth, DB session, AI provider, services
│   │   └── v1/
│   │       ├── router.py              # Router terversi /api/v1
│   │       └── endpoints/
│   │           ├── health.py          # /health/live, /health/ready + alias /api/v1/health/*
│   │           ├── users.py           # GET /api/v1/users/me (100% kompatibel Android)
│   │           ├── sync.py            # /api/v1/sync/push, /pull, /guest-migration
│   │           ├── permissions.py     # /api/v1/permissions/* (+ legacy alias /exceptions/*)
│   │           └── ai.py              # /api/v1/ai/status, /usage, /behavioral-insight
│   ├── auth/
│   │   └── firebase.py                # Inisialisasi thread-safe Firebase Admin SDK & verifikasi JWT
│   ├── core/
│   │   ├── config.py                  # Pydantic Settings v2 (dev/test/prod + serverless detection)
│   │   ├── exceptions.py              # Hierarki error terstandar & JSON error handler non-leaking
│   │   ├── logging.py                 # Structured JSON logger + redaksi token/API key/DB URL/gambar
│   │   └── security.py                # X-Request-ID, security headers, timeout guard
│   ├── db/
│   │   ├── base.py                    # SQLAlchemy 2.0 Base, naming convention, UTC TimestampMixin
│   │   └── session.py                 # Normalisasi URL Postgres cloud, NullPool, release sesi per request
│   ├── models/                        # User, UserSyncState, ControlledApp, DailyUsageRecord,
│   │                                  # BehavioralEvent, SyncOperation, PermissionRequest, AIUsageLog
│   ├── schemas/                       # Kontrak request/response Pydantic v2
│   ├── repositories/                  # Layer query async SQLAlchemy terisolasi per user
│   ├── services/                      # SyncService, PermissionService, AIService
│   ├── policies/
│   │   ├── permission_policy.py       # Aturan deterministik AI permission & kuota berbasis DB
│   │   └── progression_rules.py       # Aturan bisnis Kancingo (Level 1-10, Rank, Time Bank cap, Mode)
│   └── ai/
│       ├── factory.py                 # Factory provider eksplisit (tanpa fallback diam-diam untuk gambar)
│       ├── image_processor.py         # Validasi & penghapusan EXIF in-memory (EphemeralImage)
│       ├── prompts/                   # Template prompt permission & behavioral insight
│       └── providers/                 # BaseAIProvider, GeminiAIProvider, DeepSeekAIProvider
├── migrations/
│   ├── env.py                         # Async Alembic env dengan normalisasi URL Postgres
│   └── versions/
│       ├── 20261215_0001_initial_schema.py
│       └── 20261227_0002_offline_first_sync_and_permissions.py
├── tests/                             # 30 automated Pytest tests (mocked Firebase & AI)
├── .python-version                    # Pin runtime Python 3.12 untuk Vercel
├── vercel.json                        # Konfigurasi maxDuration 60 detik (native FastAPI routing)
├── requirements.txt                   # Dependensi produksi Vercel
├── requirements-dev.txt               # Dependensi dev & testing lokal
└── .env.example                       # Daftar variabel konfigurasi aman
```

---

## 5. Skema Basis Data & Migrasi Alembic

Skema dikelola non-destruktif melalui 2 revisi Alembic:
- `20261215_0001` — Skema awal (`users`, `exception_requests`, `evidence_photos`, `ai_usage_logs`).
- `20261227_0002 (head)` — Penambahan kolom korelasi klien pada `exception_requests` (`client_request_id`, `package_name`, `app_name`, `sync_revision`) dan 5 tabel sinkronisasi offline-first. Tabel legacy `evidence_photos` dibiarkan non-destruktif tanpa penulisan baru.

```mermaid
erDiagram
    USERS ||--o| USER_SYNC_STATES : "memiliki state sync"
    USERS ||--o{ CONTROLLED_APPS : "mengunci aplikasi"
    USERS ||--o{ DAILY_USAGE_RECORDS : "mencatat harian"
    USERS ||--o{ BEHAVIORAL_EVENTS : "mencatat event imutabel"
    USERS ||--o{ SYNC_OPERATIONS : "idempotency ledger"
    USERS ||--o{ EXCEPTION_REQUESTS : "riwayat izin AI (metadata)"
    USERS ||--o{ AI_USAGE_LOGS : "audit token AI"
    EXCEPTION_REQUESTS ||--o{ AI_USAGE_LOGS : "referensi opsional"

    USERS {
        uuid id PK
        varchar firebase_uid UK
        timestamptz created_at
        timestamptz updated_at
    }

    USER_SYNC_STATES {
        uuid id PK
        uuid user_id FK, UK
        bigint sync_revision "Monotonic server cursor"
        jsonb preferences
        int preferences_version
        int locker_version
        varchar protection_mode "light | medium | high | custom | behavioral_insight"
        int starting_daily_limit_minutes
        int daily_time_bank_minutes
        int time_bank_used_minutes_today
        varchar time_bank_date_key "YYYY-MM-DD"
        int current_level "1..10"
        varchar highest_rank_achieved "BRONZE..DIAMOND"
        jsonb unlocked_ranks
        jsonb processed_evaluation_ids
        int focus_streak_days
        int emergency_unlock_count
        int blocked_attempt_count
    }

    CONTROLLED_APPS {
        uuid id PK
        uuid user_id FK
        varchar package_name "UK (user_id, package_name)"
        timestamptz added_at
        timestamptz cooldown_ends_at
        int version
        boolean is_deleted "Tombstone penghapusan"
        timestamptz deleted_at
        bigint sync_revision
    }

    DAILY_USAGE_RECORDS {
        uuid id PK
        uuid user_id FK
        varchar date_key "UK (user_id, date_key)"
        int total_minutes
        int controlled_apps_minutes
        int daily_limit_minutes
        boolean is_compliant
        bigint sync_revision
    }

    BEHAVIORAL_EVENTS {
        uuid id PK
        uuid user_id FK
        varchar client_event_id "UK (user_id, client_event_id)"
        varchar event_type "punishment | level_progression | emergency_unlock | ..."
        jsonb payload
        timestamptz occurred_at
        bigint sync_revision
    }

    SYNC_OPERATIONS {
        uuid id PK
        uuid user_id FK
        varchar operation_id "UK (user_id, operation_id)"
        varchar operation_type "push | guest_migration"
        jsonb response_payload
    }

    EXCEPTION_REQUESTS {
        uuid id PK
        uuid user_id FK
        varchar client_request_id "UK (user_id, client_request_id)"
        varchar package_name
        varchar app_name
        text reason
        int requested_minutes
        enum status "pending | processing | approved | rejected | failed"
        jsonb ai_decision
        bigint sync_revision
    }
```

---

## 6. Arsitektur Sinkronisasi Offline-First & Guest Migration

### Prinsip Sinkronisasi
- **Kursor Revisi Server (`sync_revision`)**: Setiap mutasi cloud menaikkan penghitung monotonik server sehingga urutan sinkronisasi tidak pernah bergantung pada jam perangkat Android.
- **Idempotensi Ganda**:
  1. Setiap request `POST /api/v1/sync/push` dan `POST /api/v1/sync/guest-migration` membawa `operation_id`; pengulangan akibat *network retry* mengembalikan respons identik (`idempotent_replay: true`) tanpa efek samping ganda.
  2. Setiap event perilaku membawa `client_event_id` unik per user sehingga hukuman demosi, evaluasi mingguan, dan Emergency Unlock **tidak pernah diterapkan dua kali**.

### Aturan Resolusi Konflik & Bisnis Kancingo
- **Preferensi Pengguna**: *Version-based Last-Write-Wins* — versi offline lama dicatat di `conflicts[]` dan tidak menimpa data cloud yang lebih baru.
- **Global Time Bank**: Satu saldo global (bukan per aplikasi), batas *stacking* maksimum **1 alokasi harian**, sinkronisasi berulang pada tanggal yang sama tidak pernah menambah kuota atau mengurangi menit terpakai.
- **App Locker & Penghapusan**: Mode `light`, `medium` (`balanced`), `high` (`intensive`), `custom`, `behavioral_insight` didukung penuh; mengganti mode **tidak pernah mereset Level**. Penghapusan aplikasi menggunakan *tombstone* (`is_deleted = true`). WhatsApp tidak pernah masuk rekomendasi media sosial otomatis.
- **Global Progression (Level 1–10)**: `Bronze` (1–2), `Silver` (3–4), `Gold` (5–6), `Platinum` (7–8), `Diamond` (9–10). Demosi akibat hukuman **tidak pernah menambah kuota harian Time Bank**.
- **Guest Mode Migration (`POST /api/v1/sync/guest-migration`)**:
  - `detect_conflict_only` *(default)*: Memeriksa apakah akun cloud sudah memiliki progres; mengembalikan ringkasan konflik tanpa menimpa data cloud.
  - `merge_non_destructive`: Menggabungkan aplikasi terkontrol dan event secara aman (deduplikasi ID stabil), mempertahankan batas Time Bank lebih ketat, dan menggabungkan *unlocked ranks*.
  - `keep_existing_cloud`: Mempertahankan data cloud yang ada.

---

## 7. Verifikasi Izin AI & Kebijakan Privasi Gambar (Zero Persistent Storage)

Backend **tidak menyimpan foto bukti secara permanen** di PostgreSQL, disk lokal, S3, Firebase Storage, maupun Vercel Blob (`evidence_retention_days = 0`):

1. Android memilih gambar dari galeri (foto asli di galeri pengguna tetap utuh dan tidak pernah disentuh/dihapus oleh backend) lalu mengirim salinan sementara ke `POST /api/v1/permissions/verify`.
2. `TemporaryImageProcessor` membaca unggahan secara *streaming* di memori dan memvalidasi:
   - Ukuran unggahan `<= MAX_IMAGE_UPLOAD_MB` (default **`4.0 MB`**, aman di bawah batas body `4.5 MB` Vercel).
   - *Magic bytes* biner (`JPEG`, `PNG`, `WEBP`) + verifikasi Pillow.
   - Dimensi maksimum (`4096x4096`) dan batas total piksel (`16 MP`) untuk mencegah *decompression bomb*.
   - Penghapusan total metadata **EXIF, GPS, XMP, IPTC, dan komentar**.
3. `AIService` memeriksa bahwa provider aktif secara eksplisit mendukung visi multimodal (`supports_vision == True`). Jika provider tidak mendukung visi (misalnya DeepSeek teks default), sistem mengembalikan `503 AI_VISION_NOT_SUPPORTED` dan **tidak pernah diam-diam meneruskan gambar ke provider lain**.
4. Rekomendasi JSON AI dievaluasi secara deterministik oleh `PermissionPolicy`:
   - Kuota berbasis PostgreSQL: default maks. `5` permintaan/jam dan `10` permintaan/hari.
   - Penolakan otomatis jika skor `confidence < 0.65` atau muncul `risk_flags` kritis (`fabricated_evidence`, `screenshot_manipulation`, `policy_abuse`, `unrelated_image`, `prompt_injection`).
   - Pemotongan durasi keras: `approved_minutes = min(requested_minutes, suggested_minutes, 15)`.
   - Jika AI *timeout* atau error, status menjadi `failed` dan **tidak pernah auto-approve**.
5. Di dalam blok `finally` (baik saat sukses maupun error), `EphemeralImage.release()` menolkan seluruh byte memori dan melepaskannya segera. Hanya metadata keputusan terstruktur yang tersimpan di `exception_requests`.

---

## 8. Behavioral Insight (Advisory AI)

Endpoint `POST /api/v1/ai/behavioral-insight` disiapkan untuk fitur analisis perilaku:
- Menerima **hanya ringkasan teragregasi tanpa PII** (`period_days`, `protection_mode`, `current_level`, `focus_streak_days`, rata-rata menit harian, kepatuhan, jumlah pelanggaran/izin) dengan `extra="forbid"` yang otomatis menolak field sensitif (email, token, ID mentah).
- Dapat dijalankan memakai **DeepSeek** (`AI_INSIGHT_PROVIDER=deepseek`) maupun **Gemini** tanpa memerlukan model visi.
- Bersifat murni *advisory* (`advisory_only: true`) dan **tidak pernah mengubah level, kuota, hukuman, atau saldo Time Bank**.

---

## 9. Spesifikasi Kontrak REST API

Seluruh respons memakai amplop JSON seragam (`{"success": true, "data": ..., "message": "..."}` atau `{"success": false, "error": {"code": "...", "message": "..."}}`).

| Method | Endpoint | Auth | Keterangan |
| --- | --- | --- | --- |
| `GET` | `/health/live` | Publik | Liveness probe (alias: `/api/v1/health`) |
| `GET` | `/health/ready` | Publik | Readiness probe koneksi Neon Postgres — independen dari ketersediaan AI (alias: `/api/v1/health/ready`) |
| `GET` | `/api/v1/users/me` | Bearer | Referensi user backend + `policy_limits` (`evidence_retention_days: 0`) |
| `POST` | `/api/v1/sync/push` | Bearer | Unggah batch perubahan offline secara idempoten |
| `GET` | `/api/v1/sync/pull` | Bearer | Unduh full backup (`?since_revision=0`) atau delta inkremental (`?since_revision=<n>`) |
| `POST` | `/api/v1/sync/guest-migration` | Bearer | Migrasi data Guest Mode ke akun terautentikasi |
| `POST` | `/api/v1/permissions/verify` | Bearer | Verifikasi izin AI dengan foto sementara in-memory (legacy alias: `POST /api/v1/exceptions`) |
| `GET` | `/api/v1/permissions` | Bearer | Riwayat metadata keputusan izin (legacy alias: `GET /api/v1/exceptions`) |
| `GET` | `/api/v1/permissions/{request_id}` | Bearer | Detail satu metadata keputusan izin (legacy alias: `GET /api/v1/exceptions/{request_id}`) |
| `DELETE` | `/api/v1/permissions/{request_id}` | Bearer | Hapus metadata keputusan jika tidak sedang `processing` (legacy alias: `DELETE /api/v1/exceptions/{request_id}`) |
| `GET` | `/api/v1/ai/status` | Bearer | Metadata provider/model AI aktif & `supports_vision` (tanpa API key) |
| `GET` | `/api/v1/ai/usage` | Bearer | Riwayat audit pemakaian token AI milik user |
| `POST` | `/api/v1/ai/behavioral-insight` | Bearer | Analisis pola perilaku teragregasi non-PII (advisory only) |

---

## 10. Status Integrasi Android & Produksi Live

### Status Deployment Produksi (Terverifikasi 2026-12-27)
- **Production URL**: `https://kancingo-backend.vercel.app` (Vercel project `kancingo-backend`, region `sin1`, Python `3.12`)
- **Database Produksi**: Neon PostgreSQL 16 (`kancingo-backend` / `aws-ap-southeast-1`, database `kancingo`, Alembic `20261227_0002 (head)`)
- **Verifikasi End-to-End Aktual**:
  - `GET /health/live` & `GET /health/ready` → `200 OK` (`database: "connected"`), `GET /docs` → `404` (nonaktif di produksi).
  - Aplikasi Android **Kancingo-Mobile** (`KANCINGO_DEBUG_BASE_URL=https://kancingo-backend.vercel.app/`) berhasil login via Google/Firebase dan memanggil `GET /api/v1/users/me` (`200 OK`), menampilkan **`Retensi bukti: 0 hari`** pada layar Settings, serta menyimpan 2 akun user terverifikasi di tabel `users` Neon tanpa server lokal.
  - Automated backend test suite: **30/30 Pytest passed**.

### Status Kesiapan Fitur di Klien Android (`Kancingo-Mobile`)
- **Sudah terhubung live**: `GET /api/v1/users/me` (sinkronisasi profil & policy limits + mode offline-first Room + Guest Mode).
- **Siap disambungkan di tahap integrasi Android berikutnya**:
  1. Mengganti `DeferredBackendSyncTransport` dengan Retrofit transport ke `POST /api/v1/sync/push` & `GET /api/v1/sync/pull` (serta `POST /api/v1/sync/guest-migration`).
  2. Mengganti `PendingBackendAiVerificationDataSource` dengan Retrofit multipart upload ke `POST /api/v1/permissions/verify` (setelah `GEMINI_API_KEY` Google AI Studio ditambahkan pada Environment Variables Vercel).
