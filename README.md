# Kancingo Backend

Backend REST API untuk aplikasi Android **Kancingo** — aplikasi pengunci aplikasi (*app locker*) dan pengelola kebiasaan digital.

Backend ini dirancang dengan arsitektur modular (*clean architecture*), verifikasi autentikasi Firebase Admin SDK, penyimpanan foto bukti privat pada VPS (dengan pembersihan metadata EXIF & retensi 30 hari), integrasi penyedia AI yang dapat ditukar (**Google Gemini** & **DeepSeek**), dan kebijakan validasi backend deterministik.

---

## 1. Arsitektur Hybrid

Kancingo membagi tanggung jawab secara tegas agar data tidak tergandakan tanpa alasan teknis:

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                    Android App (Room DB + Time Bank)                    │
│  • Penguncian & pemantauan aplikasi secara lokal                        │
│  • Saldo Time Bank (sumber kebenaran tetap di Android)                  │
│  • Validasi independen sebelum menerapkan tambahan waktu                │
└───────────────┬─────────────────────────────────────────┬───────────────┘
                │ Auth & Profil/Preferensi                │ REST API (HTTPS)
                ▼                                         ▼
┌───────────────────────────────┐        ┌────────────────────────────────┐
│           Firebase            │        │       Nginx Reverse Proxy      │
│ • Firebase Authentication     │        │ • TLS/HTTPS, body limit 6 MB   │
│ • UID, profil, pengaturan     │        │ • Reverse proxy timeout        │
│ • Sinkronisasi antarperangkat │        └───────────────┬────────────────┘
└───────────────▲───────────────┘                        │
                │ Verifikasi ID Token                    ▼
                │ (Firebase Admin SDK)   ┌────────────────────────────────┐
                └────────────────────────┤     FastAPI Backend (VPS)      │
                                         │ • Otorisasi & kepemilikan data │
                                         │ • Rate limiter & Policy Engine │
                                         │ • AI Adapter (Gemini/DeepSeek) │
                                         │ • Private Evidence Storage     │
                                         └───────┬────────────────┬───────┘
                                                 │                │
                                                 ▼                ▼
                                       ┌──────────────────┐ ┌──────────────┐
                                       │   PostgreSQL 16  │ │ Volume Privat│
                                       │ • users (ref)    │ │ Foto Bukti   │
                                       │ • exception_req  │ │ (UUID, 30h)  │
                                       │ • evidence_photo │ └──────────────┘
                                       │ • ai_usage_logs  │
                                       └──────────────────┘
```

### Batasan Keamanan Kritis
- **AI hanya pemberi rekomendasi** (`approve`, `reject`, `manual_review`). AI tidak pernah membuka kunci aplikasi, mengubah saldo Time Bank, atau melewati aturan penguncian Android.
- **Backend selalu menerapkan kebijakan deterministik** (batas maksimum menit, kuota per jam/harian, ambang confidence, dan *risk flags* kritis).
- **Android wajib melakukan validasi independen** sebelum menerapkan tambahan waktu.
- **Foto bukti tidak pernah dibuka melalui URL publik** dan metadata EXIF dihapus sebelum disimpan dan dikirim ke AI.

---

## 2. Teknologi yang Digunakan

- **Python 3.12+** & **FastAPI** (async REST API)
- **PostgreSQL 16** + **SQLAlchemy 2.0** (async `asyncpg`) + **Alembic**
- **Pydantic v2** & **pydantic-settings**
- **Firebase Admin SDK** untuk verifikasi Firebase ID Token
- **HTTPX** untuk komunikasi HTTP asinkron ke Gemini & DeepSeek
- **Pillow** untuk verifikasi gambar dan penghapusan metadata EXIF
- **Docker**, **Docker Compose**, dan **Nginx**
- **Pytest** & **pytest-asyncio**

---

## 3. Struktur Proyek

```text
kancingo-backend/
├── app/
│   ├── main.py
│   ├── core/          # config, security middleware, logging JSON, exceptions, rate limiter
│   ├── api/v1/        # router & endpoints (health, users, exceptions, ai)
│   ├── auth/          # verifikasi token Firebase & dependencies
│   ├── database/      # SQLAlchemy 2.0 async engine, session, base
│   ├── models/        # User, ExceptionRequest, EvidencePhoto, AIUsageLog
│   ├── schemas/       # skema Pydantic v2 & envelope respons standar
│   ├── repositories/  # layer akses database
│   ├── services/      # ExceptionService, StorageService, AIService, UserService
│   ├── ai/            # abstraksi BaseAIProvider, factory, Gemini & DeepSeek providers
│   └── policies/      # ExceptionPolicy deterministik
├── migrations/        # migrasi Alembic (async)
├── scripts/           # cleanup_expired_evidence.py (retensi 30 hari)
├── tests/             # pengujian otomatis Pytest
├── storage/evidence/  # direktori penyimpanan privat lokal
├── nginx/nginx.conf
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
├── .env.example
└── README.md
```

---

## 4. Pengaturan Lingkungan Pengembangan Lokal

### Prasyarat
- Python 3.12+
- PostgreSQL 16 (atau Docker)

### Instalasi Lokal

```bash
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` sesuai konfigurasi lokal Anda, lalu jalankan migrasi database:

```bash
alembic upgrade head
```

Jalankan server pengembangan:

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Pada mode `APP_ENV=development`, dokumentasi interaktif tersedia di:
- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

Pada mode `APP_ENV=production`, `/docs`, `/redoc`, dan `/openapi.json` **dinonaktifkan otomatis**.

---

## 5. Pengaturan Firebase Authentication

1. Unduh private key Service Account dari Firebase Console dan letakkan di root proyek backend dengan nama:
   `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` (JANGAN commit ke Git — file sudah ada di `.gitignore` dan `.dockerignore`).
2. Set environment variable (lokal default sudah menunjuk ke root proyek secara absolut berbasis lokasi modul konfigurasi):
   ```env
   FIREBASE_SERVICE_ACCOUNT_PATH=./kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
   FIREBASE_CHECK_REVOKED=true
   ```
   Untuk Docker, `docker-compose.yml` otomatis me-mount file tersebut secara read-only ke `/run/secrets/kancingo-firebase-adminsdk-fbsvc-884ae514f2.json`.
3. Aplikasi Android mengirim ID Token pada header setiap request terautentikasi:
   ```http
   Authorization: Bearer <firebase_id_token>
   ```

Lihat panduan lengkap, keamanan kredensial, dan prosedur rotasi key pada [docs/FIREBASE_SETUP.md](docs/FIREBASE_SETUP.md).

---

## 6. Pengaturan PostgreSQL & Migrasi Alembic

Pastikan `DATABASE_URL` menggunakan driver async `postgresql+asyncpg://`:

```env
DATABASE_URL=postgresql+asyncpg://kancingo:STRONG_PASSWORD@db:5432/kancingo
```

Perintah migrasi:

```bash
# Terapkan semua migrasi
alembic upgrade head

# Rollback 1 revisi
alembic downgrade -1

# Membuat migrasi baru setelah perubahan model
alembic revision --autogenerate -m "deskripsi perubahan"
```

Di dalam Docker:

```bash
docker compose exec api alembic upgrade head
```

---

## 7. Konfigurasi Environment Variable

Lihat [`.env.example`](.env.example) untuk daftar lengkap. Ringkasan variabel utama:

| Variabel | Wajib (Prod) | Deskripsi |
| --- | --- | --- |
| `APP_ENV` | Ya | `development`, `staging`, `production`, atau `test` |
| `SECRET_KEY` | Ya | Kunci rahasia aplikasi (minimal 32 karakter di produksi) |
| `DATABASE_URL` | Ya | URL koneksi PostgreSQL async (`postgresql+asyncpg://...`) |
| `FIREBASE_SERVICE_ACCOUNT_PATH` | Ya | Path file JSON Firebase Service Account |
| `FIREBASE_CHECK_REVOKED` | Opsional | `true` untuk memeriksa pencabutan token Firebase |
| `STORAGE_PATH` | Ya | Direktori privat penyimpanan foto bukti |
| `MAX_UPLOAD_SIZE` | Opsional | Batas ukuran file dalam byte (default `5242880` = 5 MB) |
| `EVIDENCE_RETENTION_DAYS` | Opsional | Masa retensi foto bukti dalam hari (default `30`) |
| `AI_PROVIDER` | Ya | `gemini` atau `deepseek` |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | Jika `gemini` | Kunci API & model Gemini (mis. `gemini-2.5-flash`) |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_MODEL` | Jika `deepseek` | Kunci API & model DeepSeek (mis. `deepseek-chat`) |
| `DEEPSEEK_SUPPORTS_VISION` | Opsional | `true` jika endpoint DeepSeek mendukung input gambar multimodal |
| `AI_TIMEOUT_SECONDS` / `AI_MAX_RETRIES` | Opsional | Batas waktu & jumlah percobaan ulang AI |
| `CORS_ORIGINS` | Ya | Daftar origin yang diizinkan, dipisah koma (wildcard `*` dilarang di produksi) |

> **Estimasi biaya AI**: `estimated_cost` hanya dihitung jika tarif `*_INPUT_COST_PER_1M_TOKENS` dan `*_OUTPUT_COST_PER_1M_TOKENS` dikonfigurasi secara eksplisit di environment dan sesuai dengan harga penyedia aktual. Jika dibiarkan kosong, kolom tetap `null`.

---

## 8. Dokumentasi Endpoint API

Semua respons JSON mengikuti format envelope standar:

**Berhasil:**
```json
{
  "success": true,
  "data": {},
  "message": "Permintaan berhasil diproses."
}
```

**Gagal:**
```json
{
  "success": false,
  "error": {
    "code": "INVALID_REQUEST",
    "message": "Permintaan yang dikirim tidak valid."
  }
}
```

### Daftar Endpoint

| Method | Path | Auth | Deskripsi |
| --- | --- | --- | --- |
| `GET` | `/api/v1/health` | Tidak | Liveness check layanan |
| `GET` | `/api/v1/health/ready` | Tidak | Readiness check termasuk koneksi PostgreSQL |
| `GET` | `/api/v1/users/me` | Bearer | Referensi akun backend & batas kebijakan aktif |
| `POST` | `/api/v1/exceptions` | Bearer | Buat permintaan pengecualian (`multipart/form-data`) + evaluasi AI & policy |
| `GET` | `/api/v1/exceptions` | Bearer | Riwayat permintaan milik user (pagination, sorting, filter `status`) |
| `GET` | `/api/v1/exceptions/{request_id}` | Bearer | Detail satu permintaan milik user |
| `GET` | `/api/v1/exceptions/{request_id}/evidence` | Bearer | Unduh/tampilkan foto bukti privat setelah verifikasi kepemilikan |
| `DELETE` | `/api/v1/exceptions/{request_id}` | Bearer | Hapus permintaan & foto bukti (ditolak `409` jika sedang `processing`) |
| `GET` | `/api/v1/ai/status` | Bearer | Status penyedia AI aktif & batas kebijakan (tanpa API key) |
| `GET` | `/api/v1/ai/usage` | Bearer | Riwayat log penggunaan AI milik user |

### Contoh Request API

**1. Membuat Permintaan Pengecualian:**
```bash
curl -X POST https://api.kancingo.example.com/api/v1/exceptions \
  -H "Authorization: Bearer <FIREBASE_ID_TOKEN>" \
  -F "reason=Perlu membuka WhatsApp untuk menerima kode OTP dari kampus." \
  -F "requested_minutes=5" \
  -F "evidence=@./bukti.jpg;type=image/jpeg"
```

**2. Mengambil Riwayat Permintaan dengan Pagination & Filter:**
```bash
curl "https://api.kancingo.example.com/api/v1/exceptions?status=approved&limit=10&offset=0&sort_order=desc" \
  -H "Authorization: Bearer <FIREBASE_ID_TOKEN>"
```

**3. Mengambil Foto Bukti Privat:**
```bash
curl -H "Authorization: Bearer <FIREBASE_ID_TOKEN>" \
  https://api.kancingo.example.com/api/v1/exceptions/<REQUEST_UUID>/evidence \
  --output evidence.jpg
```

---

## 9. Deployment Docker di VPS (1 vCPU / 2 GB RAM)

1. Siapkan direktori sertifikat, file kredensial Firebase, & file `.env`:
   ```bash
   mkdir -p certs
   cp .env.example .env
   # Letakkan kancingo-firebase-adminsdk-fbsvc-884ae514f2.json di root proyek
   chmod 600 kancingo-firebase-adminsdk-fbsvc-884ae514f2.json .env
   ```
2. Pastikan `APP_ENV=production`, `SECRET_KEY` acak >= 32 karakter, password PostgreSQL kuat, dan API key penyedia AI terisi di `.env`.
3. Bangun dan jalankan stack:
   ```bash
   docker compose up -d --build
   ```
4. Jalankan migrasi database:
   ```bash
   docker compose exec api alembic upgrade head
   ```
5. Verifikasi kesehatan layanan:
   ```bash
   curl http://localhost/api/v1/health/ready
   ```

### Mengaktifkan HTTPS dengan Let's Encrypt
1. Dapatkan sertifikat TLS untuk domain Anda (mis. melalui Certbot di host VPS).
2. Salin atau mount `fullchain.pem` dan `privkey.pem` ke `./certs/`.
3. Buka `nginx/nginx.conf`, aktifkan redirect HTTP→HTTPS dan blok `server` port `443`, sesuaikan `server_name`.
4. Reload Nginx:
   ```bash
   docker compose exec nginx nginx -t && docker compose exec nginx nginx -s reload
   ```

---

## 10. Kebijakan Retensi Foto (30 Hari)

Foto bukti disimpan di volume privat Docker (`evidence_data`) dengan nama file acak berbasis UUID, tanpa metadata EXIF.

Jalankan pembersihan berkala melalui cron host VPS (contoh: setiap hari pukul 03:00 UTC):

```cron
0 3 * * * cd /opt/kancingo-backend && docker compose exec -T api python -m scripts.cleanup_expired_evidence >> /var/log/kancingo-retention.log 2>&1
```

---

## 11. Backup dan Restore

### Backup PostgreSQL
```bash
docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "backup_db_$(date +%F).dump"
```

### Restore PostgreSQL
```bash
cat backup_db_2026-12-15.dump | docker compose exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists
```

### Backup Volume Foto Bukti
```bash
docker run --rm \
  -v kancingo-backend_evidence_data:/source:ro \
  -v "$(pwd)/backups":/backup \
  alpine tar czf "/backup/evidence_$(date +%F).tar.gz" -C /source .
```

### Restore Volume Foto Bukti
```bash
docker run --rm \
  -v kancingo-backend_evidence_data:/target \
  -v "$(pwd)/backups":/backup:ro \
  alpine sh -c "rm -rf /target/* && tar xzf /backup/evidence_2026-12-15.tar.gz -C /target"
```

---

## 12. Pengujian Otomatis

Pengujian menggunakan `pytest` dengan database SQLite in-memory/async, serta mock untuk Firebase Authentication dan penyedia AI sehingga tidak memerlukan kredensial atau API key asli:

```bash
pytest -v
```

---

## 13. Pertimbangan Keamanan & Pengembangan Berikutnya

- **Firebase App Check / Play Integrity**: Dapat ditambahkan sebagai lapisan verifikasi integritas perangkat Android di atas Firebase Auth (App Check tidak otomatis melindungi endpoint FastAPI khusus kecuali token App Check diverifikasi secara eksplisit pada backend).
- **Distributed Rate Limiting**: Rate limiter bawaan berbasis in-memory ringan (optimal untuk VPS tunggal). Jika backend di-scale ke beberapa instance, ganti backend rate limiter ke Redis.
- **Ekstensi Langganan & Premium**: Tabel `users` dan dataclass `PolicyLimits` dirancang agar penambahan tabel `subscriptions` atau `entitlements` di masa depan cukup memetakan tier pengguna ke `PolicyLimits` tanpa mengubah kontrak inti endpoint.

