# Dokumentasi Teknis & Arsitektur Aplikasi Kancingo (v2 — Offline-First & Serverless)

Dokumen ini merangkum arsitektur ekosistem **Kancingo** setelah refaktorisasi **Offline-First Android (Room)** dan **Vercel Serverless Backend (FastAPI + Cloud PostgreSQL)**.

---

## 1. Konsep & Pembagian Tanggung Jawab

| Komponen | Sumber Kebenaran | Tanggung Jawab Utama |
| --- | --- | --- |
| **Android (`Kancingo-Mobile`)** | **Room SQLite Lokal** | App Locker real-time (`light`, `medium/balanced`, `high/intensive`, `custom`), Global Time Bank (batas *stacking* maks. 1 alokasi harian), statistik harian, focus streak, Global Progression Level 1–10 (`Bronze` → `Diamond`), hukuman demosi, Emergency Unlock, dan **Guest Mode** (100% offline). |
| **Firebase Authentication** | **Firebase Cloud** | Autentikasi Email/Password & Google Sign-In serta penerbitan Firebase ID Token (JWT). |
| **Backend (`Kancingo-Backend` di Vercel)** | **Cloud PostgreSQL (Neon / Supabase)** | Verifikasi Firebase ID Token, sinkronisasi & backup cloud idempoten (`/api/v1/sync/*`), migrasi data Guest Mode, verifikasi izin AI berbasis gambar sementara tanpa penyimpanan permanen (`/api/v1/permissions/verify`), serta Behavioral Insight teragregasi (`/api/v1/ai/behavioral-insight`). |

---

## 2. Arsitektur Serverless & Privasi Gambar

- **Vercel ASGI Entrypoint**: `api/index.py` mengekspor instance FastAPI `app` dengan `vercel.json` (`maxDuration: 60` dan `rewrites` ke `/api/index`).
- **Database Serverless**: `app/db/session.py` otomatis menormalkan URL `postgres://` / `postgresql://` ke `postgresql+asyncpg://`, mengekstrak `sslmode=require` ke `connect_args`, mengaktifkan `NullPool` pada runtime Vercel, dan menonaktifkan *prepared statement cache* (`statement_cache_size=0`) untuk kompatibilitas PgBouncer (Neon/Supabase).
- **Zero Persistent Image Storage**:
  - `TemporaryImageProcessor` (`app/ai/image_processor.py`) memvalidasi ukuran file (default `<= 4.0 MB`), *magic bytes* (`JPEG`/`PNG`/`WEBP`), dimensi (`<= 4096x4096`), batas piksel (`<= 16 MP`), dan menghapus seluruh metadata EXIF/GPS/XMP/IPTC **sepenuhnya di memori**.
  - Setelah penyedia AI multimodal mengembalikan rekomendasi, buffer memori `EphemeralImage` langsung dinolkan (`release()`) di dalam blok `finally` baik saat sukses maupun error.
  - Database hanya menyimpan metadata keputusan terstruktur (`exception_requests`) tanpa byte gambar atau path file.

---

## 3. Mesin Sinkronisasi Offline-First (`/api/v1/sync`)

- **Monotonic Server Cursor**: Setiap perubahan cloud menaikkan `user_sync_states.sync_revision` sehingga sinkronisasi inkremental (`GET /api/v1/sync/pull?since_revision=<n>`) tidak bergantung pada jam perangkat Android.
- **Idempotensi Ganda**:
  1. `sync_operations` menyimpan hasil per `(user_id, operation_id)` agar *network retry* mengembalikan respons identik (`idempotent_replay: true`).
  2. `behavioral_events` mengunci keunikan `(user_id, client_event_id)` sehingga hukuman demosi, evaluasi mingguan, dan Emergency Unlock **tidak pernah diterapkan dua kali**.
- **Aturan Resolusi Konflik per Kategori**:
  - **Preferensi & Locker/Time Bank**: *Version-based* — versi offline lama dicatat di `conflicts[]` dan tidak menimpa data cloud yang lebih baru; perubahan mode tidak pernah mereset Level; demosi level tidak pernah menambah kuota Time Bank harian.
  - **Controlled Apps**: Sinkronisasi penghapusan memakai *tombstone* (`is_deleted=true`).
  - **Guest Migration (`/api/v1/sync/guest-migration`)**: Mendukung `detect_conflict_only` (default aman — tidak menimpa cloud diam-diam), `merge_non_destructive` (memilih batas Time Bank lebih ketat, menggabungkan rank yang sudah terbuka, menduplikasi-aman event), dan `keep_existing_cloud`.

---

## 4. Provider AI & Behavioral Insight

- **Pemisahan Kapabilitas**:
  - `GeminiAIProvider`: Mendukung verifikasi izin multimodal (`supports_vision=True`) dan Behavioral Insight teks.
  - `DeepSeekAIProvider`: Mendukung Behavioral Insight teks (`AI_INSIGHT_PROVIDER=deepseek`), dan menolak verifikasi gambar dengan `503 AI_VISION_NOT_SUPPORTED` kecuali `DEEPSEEK_SUPPORTS_VISION=true` dikonfigurasi secara eksplisit (tidak pernah diam-diam mengirim gambar sensitif ke provider lain).
- **Behavioral Insight (`POST /api/v1/ai/behavioral-insight`)**:
  - Hanya menerima metrik teragregasi (`extra="forbid"` menolak field PII seperti email/token/ID).
  - Murni *advisory* (`advisory_only: true`) dan tidak mengubah level, kuota, hukuman, atau Time Bank pengguna.
