# Laporan Audit & Pengujian Aktual Integrasi Firebase Admin SDK

- **Tanggal Audit**: 2026-12-16
- **Workspace**: `c:\Users\NOSVERATU\Documents\Proyek\Kancingo-Backend`
- **Lingkungan Pengujian**: Windows, Python 3.15.2 (`.venv`), `pytest 9.2.0`, `firebase-admin 7.8.0`
- **Ruang Lingkup**: Audit kode, konfigurasi, pengujian unit/mock, pengujian aktual Firebase Admin SDK lokal (tanpa mencetak isi kredensial), keamanan Git, dan konfigurasi Docker.

---

## 1. Ringkasan Eksekutif (Jumlah PASS / FAIL / BLOCKED)

Ringkasan dari **11 pemeriksaan audit utama** yang dijalankan:

| Status | Jumlah | Keterangan |
| --- | --- | --- |
| **PASS** | **9** | Implementasi kode, konfigurasi path absolut, keberadaan Service Account lokal, 32/32 unit test, 11/11 mock auth test, inisialisasi singleton + pemanggilan live read-only Firebase Auth API, penolakan token palsu & tanpa token pada `/api/v1/users/me` (real verifier), pengecualian Git & secret scan, dan audit statis Dockerfile/`.dockerignore`/`docker-compose.yml` |
| **FAIL** | **0** | Tidak ditemukan kegagalan fungsional atau kebocoran kredensial |
| **BLOCKED** | **2** | (1) Verifikasi `/api/v1/users/me` menggunakan **Firebase ID Token asli** dari pengguna login belum tersedia; (2) Verifikasi build & runtime **Docker image/container** terblokir karena Docker tidak terpasang di mesin lokal |

---

## 2. Matriks Hasil Audit Detail

| No | Item Audit | Status | Hasil Aktual |
| --- | --- | --- | --- |
| 1 | Pemeriksaan `app/auth/firebase.py` & `app/auth/dependencies.py` | **PASS** | Inisialisasi singleton thread-safe (`_FIREBASE_INIT_LOCK`), validasi file & struktur JSON tanpa log rahasia, `HTTPBearer` + header `Authorization` ketat, UID hanya dari `verify_id_token()`, mapping error `401`/`403`/`503` tepat |
| 2 | Pemeriksaan `app/core/config.py` | **PASS** | `PROJECT_ROOT = Path(__file__).resolve().parents[2]`, default `FIREBASE_SERVICE_ACCOUNT_PATH=./kancingo-firebase-adminsdk-fbsvc-884ae514f2.json`, dan `resolved_firebase_service_account_path` menyelesaikan path relatif terhadap `PROJECT_ROOT` (bukan CWD terminal) |
| 3 | Service Account tersedia di root proyek & dipakai SDK | **PASS** | File `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` ada di root proyek; terverifikasi path tetap cocok meski CWD dipindah ke `tempfile.gettempdir()` (`PATH_MATCHES_ROOT_INDEPENDENT_OF_CWD: True`) |
| 4 | Seluruh unit test (`pytest -v`) | **PASS** | `.\.venv\Scripts\python.exe -m pytest -v` → **32 passed, 0 failed, 0 warnings (1.83s)**. Catatan: `python -m pytest -v` global gagal (`No module named pytest`) karena dependensi terisolasi di `.venv` |
| 5 | Pengujian autentikasi menggunakan mock | **PASS** | `.\.venv\Scripts\python.exe -m pytest -v tests/test_auth.py tests/test_firebase_integration.py` → **11 passed, 0 failed (0.35s)** mencakup singleton init, file hilang/rusak, token valid/invalid/expired/revoked, akun disabled, spoofed UID ditolak, isolasi user, dan gangguan Firebase `503` |
| 6 | Pengujian nyata Firebase Admin SDK lokal (tanpa cetak kredensial) | **PASS** | Inisialisasi nyata berhasil satu kali (`REAL_SDK_INIT_SINGLETON: True`) dan pemanggilan HTTPS baca-saja `firebase_admin.auth.list_users(max_results=1)` diterima server Google/Firebase Auth (`LIVE_FIREBASE_AUTH_API_CALL: PASS`) tanpa mencetak field rahasia atau data pengguna |
| 7 | Verifikasi `/api/v1/users/me` dengan Firebase ID Token asli | **BLOCKED** | Tidak tersedia Firebase ID Token asli dari akun pengguna yang login (serta tidak tersedia Firebase Web API Key untuk menukar custom token menjadi ID token, dan audit tidak membuat/mengubah user di Firebase Project nyata) |
| 8 | Penolakan token palsu & tanpa autentikasi pada `/api/v1/users/me` | **PASS** | Diuji langsung menggunakan `FirebaseTokenVerifier` nyata (tanpa mock auth): tanpa header → `401 MISSING_TOKEN`, header `Basic` → `401 INVALID_AUTH_HEADER`, JWT palsu → `401 INVALID_TOKEN`, string acak → `401 INVALID_TOKEN` |
| 9a | Audit Git (`.gitignore` & tracking) | **PASS** | `git check-ignore -v kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` cocok pada `Kancingo-Backend/.gitignore:24:*firebase-adminsdk*.json`; `git ls-files` kosong (tidak terlacak Git) |
| 9b | Audit Secret Hygiene pada Kode Sumber | **PASS** | Pemindaian `BEGIN PRIVATE KEY`, `gserviceaccount.com`, dan `private_key_id` di seluruh `.py`, `.yml`, `.yaml`, `.md`, dan `Dockerfile` hanya menemukan konfigurasi redaction (`logging.py`) dan dummy string unit test (`tests/test_firebase_integration.py`) |
| 9c | Audit Docker Image & Compose (`Dockerfile`, `.dockerignore`, `docker-compose.yml`) | **PASS (Statis) / BLOCKED (Build Runtime)** | Secara statis: `Dockerfile` hanya menyalin `requirements.txt`, `app`, `migrations`, `scripts`, `alembic.ini`; `.dockerignore` mengecualikan `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json`; `docker-compose.yml` memakai mount `:ro` ke `/run/secrets/kancingo-firebase-adminsdk-fbsvc-884ae514f2.json`. Namun verifikasi `docker build`/`docker compose up` **BLOCKED** karena `docker` tidak terpasang di mesin lokal |

---

## 3. Perintah Aktual yang Dijalankan & Keluaran Kunci

### A. Unit Test Lengkap & Pengujian Mock Autentikasi
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
Hasil: `32 passed in 1.83s` (0 failed, 0 warnings).

```powershell
.\.venv\Scripts\python.exe -m pytest -v tests/test_auth.py tests/test_firebase_integration.py
```
Hasil: `11 passed in 0.35s` (0 failed, 0 warnings).

Pengecekan Python sistem (di luar `.venv`):
```powershell
python -m pytest -v
```
Hasil: `No module named pytest` (dependensi proyek terpasang di `.venv`, bukan di Python global).

### B. Pengujian Aktual Firebase Admin SDK Lokal & Endpoint `/api/v1/users/me` (Real Verifier)
Dijalankan skrip verifikasi Python melalui `.\.venv\Scripts\python.exe -c ...` (mengubah CWD ke temp dir, inisialisasi nyata `FirebaseTokenVerifier`, pemanggilan baca-saja `firebase_admin.auth.list_users(max_results=1)`, serta request HTTP ke `/api/v1/users/me` tanpa mock auth):

```text
PATH_MATCHES_ROOT_INDEPENDENT_OF_CWD: True
REAL_SDK_INIT_SINGLETON: True
LIVE_FIREBASE_AUTH_API_CALL: PASS has_users_count_checked: True
LIVE_NO_AUTH: 401 MISSING_TOKEN
LIVE_BAD_HEADER: 401 INVALID_AUTH_HEADER
LIVE_FAKE_JWT: 401 INVALID_TOKEN
LIVE_GARBAGE_TOKEN: 401 INVALID_TOKEN
```

Tidak ada isi file JSON, private key, `client_email`, `project_id`, maupun UID pengguna yang dicetak ke stdout atau log.

### C. Audit Git, Secret Scan, dan Ketersediaan Docker
```powershell
git rev-parse --is-inside-work-tree
git rev-parse --show-toplevel
git check-ignore -v kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
git ls-files kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
```
Hasil:
- `true` (repo Git berada di direktori induk `C:/Users/NOSVERATU/Documents/Proyek`)
- `Kancingo-Backend/.gitignore:24:*firebase-adminsdk*.json	kancingo-firebase-adminsdk-fbsvc-884ae514f2.json`
- `git ls-files` tidak mengembalikan hasil (file tidak pernah di-track)

```powershell
docker --version
```
Hasil: `docker : The term 'docker' is not recognized...` (Docker CLI tidak terpasang pada mesin lokal).

---

## 4. Masalah & Temuan Audit

Tidak ditemukan bug pemblokir (**0 FAIL**), namun terdapat **2 item BLOCKED** dan **3 temuan operasional minor** yang perlu diperhatikan:

### Item Terblokir (Wajib Diselesaikan Sebelum Produksi)
1. **Verifikasi `/api/v1/users/me` dengan Firebase ID Token Asli (`BLOCKED`)**:
   - Belum ada pengujian `200 OK` dengan ID Token asli dari aplikasi Android/klien Firebase Auth terhadap backend lokal/staging yang terhubung ke PostgreSQL.
   - **Tindakan yang dibutuhkan**: Jalankan backend lokal (`uvicorn app.main:app`), login di aplikasi Android Kancingo untuk mendapatkan ID Token (`user.getIdToken()`), lalu jalankan:
     ```bash
     curl -i http://localhost:8000/api/v1/users/me \
       -H "Authorization: Bearer <FIREBASE_ID_TOKEN_ASLI>"
     ```
2. **Build & Runtime Verification Docker (`BLOCKED`)**:
   - Mesin lokal tidak memiliki Docker sehingga belum bisa memverifikasi `docker build` (isi layer image bebas kredensial) dan `docker compose up` secara langsung.
   - **Tindakan yang dibutuhkan**: Jalankan di lingkungan dengan Docker/VPS:
     ```bash
     docker compose build api
     docker run --rm --entrypoint sh kancingo-backend-api -c "ls -la /app"
     docker compose up -d
     ```

### Temuan Operasional & Kode Minor (Non-Blocking)
1. **Izin File Mount Non-Root di Linux VPS (`docker-compose.yml` + `Dockerfile`)**:
   - Container `api` berjalan sebagai `appuser` (UID `1001`, GID `1001`). Jika file `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` di host Linux dimiliki `root:root` dengan `chmod 600`, container non-root akan gagal membacanya saat startup. Pastikan kepemilikan/izin host mengizinkan baca oleh UID `1001` (mis. `chown 1001:1001` dan `chmod 400`).
2. **Pemuatan `.env` relatif terhadap CWD pada `app/core/config.py`**:
   - Properti `resolved_firebase_service_account_path` sudah berbasis `PROJECT_ROOT` (independen dari CWD), tetapi `SettingsConfigDict(env_file=".env")` masih relatif terhadap CWD terminal. Jika aplikasi nanti dijalankan dari direktori di luar root proyek, `.env` tidak akan terbaca otomatis kecuali `env_file` diarahkan ke `PROJECT_ROOT / ".env"` atau variabel environment di-export secara eksplisit.
3. **Dependensi Hanya Terpasang di `.venv`**:
   - Menjalankan `python -m pytest -v` langsung tanpa mengaktifkan `.venv` akan gagal (`No module named pytest`). Gunakan `.\.venv\Scripts\Activate.ps1` terlebih dahulu atau panggil `.\.venv\Scripts\python.exe -m pytest -v`.
