# Laporan Status & Update Terbaru — Kancingo Backend

- **Tanggal Laporan**: 2026-12-27 (WIB)
- **Versi Backend**: `2.0.0` (Python `3.12` / FastAPI)
- **Repository**: `FatihAhmadZakaria/Kancingo-Backend` (branch `main`, commit terbaru `a0c3bb9`)
- **Production URL**: `https://kancingo-backend.vercel.app`
- **Database Produksi**: Neon Serverless PostgreSQL 16 (`kancingo-backend` / `aws-ap-southeast-1`, database `kancingo`)

---

## 1. Ringkasan Status Saat Ini

Sistem **Kancingo Backend** telah selesai direfaktorisasi menyeluruh dari arsitektur VPS/Docker menjadi **Vercel Serverless + Neon PostgreSQL 16** yang selaras dengan arsitektur **Offline-First Android (`Kancingo-Mobile`)**, dan kini **berjalan live di produksi**.

| Komponen | Status | Detail Aktual |
| --- | --- | --- |
| **API Produksi (Vercel)** | **LIVE (`READY`)** | `https://kancingo-backend.vercel.app` · Region `sin1` (Singapore) · Runtime `python3.12` · `maxDuration: 60s` · Deployment `dpl_51Ct7P6HnMKMjbR5UvgbSVdEpNM5` |
| **Database Cloud (Neon)** | **CONNECTED** | PostgreSQL 16 di `aws-ap-southeast-1` (Singapore) · 10 tabel aktif · Migrasi Alembic di `20261227_0002 (head)` |
| **Firebase Admin SDK** | **AKTIF** | Terinisialisasi dari Environment Variables terenkripsi Vercel (`FIREBASE_PROJECT_ID`, `FIREBASE_CLIENT_EMAIL`, `FIREBASE_PRIVATE_KEY`, `FIREBASE_CHECK_REVOKED=true`) |
| **Integrasi Android Live** | **TERVERIFIKASI** | `Kancingo-Mobile` berhasil memanggil `GET /api/v1/users/me` ke Vercel, menampilkan **`Retensi bukti: 0 hari`**, dan menyimpan **2 akun user** di tabel `users` Neon |
| **Zero Persistent Image Storage** | **AKTIF** | Foto bukti AI hanya diproses di memori (`TemporaryImageProcessor`), EXIF dihapus total, buffer dinolkan di `finally`, dan tidak ada penyimpanan gambar permanen |
| **Automated Tests (`pytest`)** | **PASS (30/30)** | `30 passed in 1.75s` (auth, sync idempotensi, guest migration, ephemeral image cleanup, AI providers, health, migrations) |
| **Runtime Error Scan (Vercel)** | **BERSIH** | 0 error / 0 fatal pada log runtime produksi |

---

## 2. Daftar Update Terbaru yang Telah Diselesaikan

### A. Refaktorisasi Arsitektur Backend (Offline-First & Serverless)
1. **Penghapusan Dependensi VPS/Docker & Disk Lokal**:
   - Menghapus `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `nginx/`, `certs/`, `storage/`, `scripts/cleanup_expired_evidence.py`, `app/services/storage_service.py`, `app/core/rate_limit.py`, dan endpoint unduh gambar `/api/v1/exceptions/{id}/evidence`.
   - Menambahkan entrypoint serverless Vercel (`api/index.py`), konfigurasi native FastAPI (`vercel.json`), dan pin runtime `.python-version` (`3.12`).
   - Memisahkan `requirements.txt` (produksi Vercel) dari `requirements-dev.txt` (pengujian lokal).

2. **Mesin Sinkronisasi Offline-First & Guest Migration (`/api/v1/sync/*`)**:
   - Menambahkan 5 tabel baru non-destruktif via Alembic `20261227_0002`: `user_sync_states`, `controlled_apps`, `daily_usage_records`, `behavioral_events`, dan `sync_operations`.
   - Mengimplementasikan `POST /api/v1/sync/push` (idempoten per `operation_id`, kursor revisi server monotonik, anti-duplikasi hukuman, anti-inflasi Time Bank, *tombstone* penghapusan aplikasi), `GET /api/v1/sync/pull` (full restore & incremental delta), serta `POST /api/v1/sync/guest-migration` (`detect_conflict_only`, `merge_non_destructive`, `keep_existing_cloud`).

3. **AI Permission Verification Sementara & Behavioral Insight**:
   - Mengganti penyimpanan file dengan `TemporaryImageProcessor` (`app/ai/image_processor.py`) — validasi ukuran (`<= 4.0 MB`), *magic bytes*, dimensi (`<= 4096x4096`), batas piksel (`16 MP`), penghapusan EXIF/GPS di memori, dan pembersihan buffer di `finally`.
   - Memisahkan prompt (`app/ai/prompts/`), kontrak provider (`BaseAIProvider`), dan aturan deterministik (`PermissionPolicy` dengan kuota berbasis PostgreSQL).
   - Menambahkan *capability guard* `supports_vision` agar model teks (seperti DeepSeek default) tidak memalsukan verifikasi gambar atau diam-diam meneruskan gambar ke provider lain.
   - Menambahkan `POST /api/v1/ai/behavioral-insight` (advisory only, strictly non-PII).

4. **Deployment Live ke Neon & Vercel**:
   - Membuat project Neon PostgreSQL 16 di Singapore (`aws-ap-southeast-1`) dan menjalankan `alembic upgrade head` melalui koneksi *direct* (non-pooler).
   - Membuat project Vercel `kancingo-backend` di Singapore (`sin1`) dengan 12 Environment Variables produksi dan koneksi Neon *pooled* (`-pooler`).
   - Memperbaiki routing `vercel.json` untuk mode native `framework: "fastapi"` sehingga seluruh endpoint merespons normal.

5. **Pembaruan Dokumentasi**:
   - Menghapus laporan lama yang tidak relevan (`docs/FIREBASE_AUDIT_REPORT.md` dan `docs/ANDROID_BACKEND_INTEGRATION_REPORT.md`).
   - Memperbarui `README.md`, `docs/APPLICATION_DOCUMENTATION.md`, dan `docs/FIREBASE_SETUP.md`.

---

## 3. Bukti Verifikasi Live (2026-12-27)

### Endpoint Produksi (`https://kancingo-backend.vercel.app`)
- `GET /health/live` → `200 OK` (`status: "ok"`, `version: "2.0.0"`)
- `GET /health/ready` → `200 OK` (`status: "ready"`, `database: "connected"`)
- `GET /api/v1/health` & `/api/v1/health/ready` → `200 OK`
- `GET /api/v1/users/me` (tanpa/token tidak valid) → `401 Unauthorized`
- `GET /api/v1/users/me` (dengan Firebase ID Token dari Android) → `200 OK`
- `GET /docs` → `404 Not Found` (dinonaktifkan otomatis di `APP_ENV=production`)

### Persistensi Data di Neon PostgreSQL (`kancingo`)
- Total akun tersinkronisasi dari aplikasi Android di tabel `users`: **2 akun terverifikasi** (tercatat masuk pukul `16:19 WIB` dan `16:23 WIB` pada `2026-12-27`).
- Aplikasi Android menampilkan kartu **KEBIJAKAN SERVER (`/API/V1/USERS/ME`)** dengan `Maks. disetujui: 15 menit (pengajuan hingga 30 menit)`, `Kuota permintaan: 5/jam, 10/hari`, dan **`Retensi bukti: 0 hari`**.

### Pengujian Otomatis (`pytest`)
```text
30 passed in 1.75s
```
- `tests/test_auth_and_firebase.py`: 8 passed
- `tests/test_infrastructure.py`: 7 passed
- `tests/test_permissions_and_ai.py`: 8 passed
- `tests/test_sync.py`: 7 passed

---

## 4. Item yang Belum Aktif / Langkah Selanjutnya

1. **Konfigurasi API Key AI di Vercel**:
   - Tambahkan `GEMINI_API_KEY` (Google AI Studio format `AIzaSy...`) pada Environment Variables Vercel untuk mengaktifkan evaluasi foto AI live di `POST /api/v1/permissions/verify`.
   - *(Opsional)* Tambahkan `AI_INSIGHT_PROVIDER=deepseek` dan `DEEPSEEK_API_KEY` untuk mengaktifkan `POST /api/v1/ai/behavioral-insight` dengan DeepSeek.
2. **Aktifkan Auto-Deploy GitHub di Vercel Dashboard**:
   - Hubungkan repository `FatihAhmadZakaria/Kancingo-Backend` melalui **Vercel Dashboard → `kancingo-backend` → Settings → Git → Connect Git Repository** agar setiap `git push` ke `main` otomatis men-deploy versi terbaru.
3. **Integrasi Lanjutan di `Kancingo-Mobile`**:
   - Mengganti `DeferredBackendSyncTransport` dengan implementasi Retrofit ke `POST /api/v1/sync/push` & `GET /api/v1/sync/pull` (serta `POST /api/v1/sync/guest-migration`).
   - Mengganti `PendingBackendAiVerificationDataSource` dengan unggahan multipart ke `POST /api/v1/permissions/verify`.
