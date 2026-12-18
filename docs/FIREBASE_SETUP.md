   # Panduan Integrasi & Pengaturan Firebase Admin SDK — Kancingo Backend

   Dokumen ini menjelaskan cara mengonfigurasi, menjalankan, menguji, dan mengamankan kredensial **Firebase Admin SDK** pada backend FastAPI Kancingo.

   ---

   ## 1. Lokasi File Service Account

   Letakkan file private key Firebase Service Account secara manual di **root directory proyek backend** dengan nama:

   ```text
   <project-root>/kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
   ```

   Backend membangun path absolut secara otomatis berdasarkan lokasi file konfigurasi proyek (`app/core/config.py` → `PROJECT_ROOT`), **bukan** berdasarkan working directory terminal. Artinya, backend tetap dapat menemukan file kredensial tersebut meskipun dijalankan dari direktori kerja lain.

   ---

   ## 2. Mengatur `FIREBASE_SERVICE_ACCOUNT_PATH`

   ### Lingkungan Lokal (Default)
   Di file `.env` (salin dari `.env.example`):

   ```env
   FIREBASE_SERVICE_ACCOUNT_PATH=./kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
   FIREBASE_CHECK_REVOKED=false
   ```

   - Jika `FIREBASE_SERVICE_ACCOUNT_PATH` tidak diisi, backend otomatis menggunakan `./kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` relatif terhadap root proyek.
   - Untuk produksi, disarankan mengaktifkan `FIREBASE_CHECK_REVOKED=true` agar token yang telah dicabut (*revoked*) langsung ditolak.

   ### Lingkungan Docker / VPS
   Di dalam container Docker, gunakan path absolut tujuan mount:

   ```env
   FIREBASE_SERVICE_ACCOUNT_PATH=/run/secrets/kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
   FIREBASE_CHECK_REVOKED=true
   ```

   ---

   ## 3. Menjalankan Backend Secara Lokal

   1. Pastikan file `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` sudah berada di root proyek.
   2. Aktifkan virtual environment dan pasang dependensi:
      ```bash
      python -m venv .venv
      # Linux/macOS:
      source .venv/bin/activate
      # Windows PowerShell:
      .\.venv\Scripts\Activate.ps1

      pip install -r requirements.txt
      ```
   3. Siapkan `.env` dari `.env.example`, pastikan PostgreSQL aktif, dan jalankan migrasi:
      ```bash
      alembic upgrade head
      ```
   4. Jalankan server FastAPI:
      ```bash
      uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
      ```
   5. Saat startup, Firebase Admin SDK diinisialisasi **satu kali** (singleton, thread-safe) dan digunakan ulang untuk seluruh request berikutnya.

   ---

   ## 4. Konfigurasi Docker

   File kredensial **tidak pernah disalin** ke dalam Docker image:
   - `Dockerfile` hanya menyalin kode aplikasi (`app/`, `migrations/`, `scripts/`, `alembic.ini`, `requirements.txt`).
   - `.dockerignore` secara eksplisit mengecualikan `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json`, `*firebase-adminsdk*.json`, dan `secrets/` dari Docker build context.
   - `docker-compose.yml` melakukan volume mount **read-only (`:ro`)** saat container berjalan:

   ```yaml
   services:
   api:
      environment:
         FIREBASE_SERVICE_ACCOUNT_PATH: /run/secrets/kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
      volumes:
         - evidence_data:/app/storage/evidence
         - ./kancingo-firebase-adminsdk-fbsvc-884ae514f2.json:/run/secrets/kancingo-firebase-adminsdk-fbsvc-884ae514f2.json:ro
   ```

   Sebelum menjalankan `docker compose up -d --build` di VPS:
   1. Pastikan file `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` sudah diunggah ke root proyek di VPS dengan izin ketat:
      ```bash
      chmod 600 kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
      ```
   2. Pastikan container `api` (user non-root `appuser`, UID 1001) memiliki izin baca pada file yang di-mount (misalnya `chown 1001:1001 kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` atau `chmod 440` dengan group sesuai).

   ---

   ## 5. Menguji Firebase Authentication

   ### A. Pengujian Otomatis (Unit Test dengan Mock)
   Unit test tidak memerlukan private key asli atau akses internet:

   ```bash
   pytest -v tests/test_auth.py tests/test_firebase_integration.py
   ```

   Pengujian mencakup:
   - Inisialisasi singleton Firebase Admin SDK (hanya satu kali).
   - Penanganan file kredensial tidak ditemukan (`503 FIREBASE_CREDENTIAL_NOT_FOUND`).
   - Penanganan file JSON tidak valid atau kredensial rusak (`503 FIREBASE_CREDENTIAL_INVALID`).
   - Penolakan request tanpa Bearer token (`401 MISSING_TOKEN`) dan format header salah (`401 INVALID_AUTH_HEADER`).
   - Penolakan token tidak valid (`401 INVALID_TOKEN`), kedaluwarsa (`401 TOKEN_EXPIRED`), dicabut (`401 TOKEN_REVOKED`), serta akun dinonaktifkan (`403 USER_DISABLED`).
   - Verifikasi token valid dan pemetaan UID ke tabel `users` tanpa duplikasi.
   - Penolakan spoofed UID dari query/body/header klien (identitas selalu diambil murni dari token).
   - Isolasi kepemilikan data antar pengguna (`403 FORBIDDEN`).
   - Penanganan gangguan layanan Firebase (`503 FIREBASE_UNAVAILABLE`).

   ### B. Pengujian Integrasi Nyata dengan Firebase Project
   1. Login pengguna pada aplikasi Android Kancingo (atau Firebase Auth client SDK) dan ambil **Firebase ID Token** (`user.getIdToken()`).
   2. Kirim request ke endpoint terautentikasi backend:
      ```bash
      curl -i http://localhost:8000/api/v1/users/me \
      -H "Authorization: Bearer <FIREBASE_ID_TOKEN_ASLI>"
      ```
   3. Respons sukses (`200 OK`) akan mengembalikan `firebase_uid` yang cocok dengan UID pengguna di Firebase Console serta membuat record referensi pada tabel `users` PostgreSQL.
   4. Uji pula dengan token palsu atau tanpa header `Authorization` untuk memastikan backend mengembalikan `401 Unauthorized`.

   ---

   ## 6. Menjaga Keamanan Credential

   Wajib patuhi aturan berikut:
   - **Jangan pernah commit ke Git**: `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json` dan pola `*firebase-adminsdk*.json` sudah terdaftar di `.gitignore`. Verifikasi sebelum commit dengan `git status`.
   - **Jangan masukkan ke Docker image**: `.dockerignore` mengecualikan seluruh file kredensial; selalu gunakan read-only volume mount atau Docker Secrets.
   - **Jangan tampilkan di log atau API**: Logger JSON backend (`app/core/logging.py`) menyaring `private_key`, `client_email`, token JWT, dan pola PEM private key secara otomatis. Modul `app/auth/firebase.py` tidak pernah mengembalikan atau mencatat isi JSON kredensial.
   - **Batasi izin file di server**: Gunakan `chmod 600` (atau `440` khusus UID container) pada host VPS.
   - **Jangan pernah gunakan authentication bypass di produksi**.

   ---

   ## 7. Prosedur Penggantian (Rotasi) Credential Jika Terjadi Kebocoran

   Jika file JSON Service Account pernah tidak sengaja ter-commit, terkirim ke pihak tidak berwenang, atau dicurigai bocor:

   1. **Segera cabut key yang bocor di Firebase / Google Cloud Console**:
      - Buka **Google Cloud Console** → **IAM & Admin** → **Service Accounts**.
      - Pilih service account Firebase Admin SDK milik proyek Kancingo.
      - Buka tab **Keys**, temukan Key ID yang bocor, lalu klik **Delete** (atau **Disable** sementara lalu **Delete**).
   2. **Buat private key baru**:
      - Di tab **Keys**, klik **Add Key** → **Create new key** → pilih **JSON**.
   3. **Perbarui file di server secara aman**:
      - Hapus file key lama di VPS dan komputer lokal.
      - Unggah file JSON baru ke VPS (gunakan transfer terenkripsi seperti `scp`/`sftp`), atur permission ketat, dan perbarui `FIREBASE_SERVICE_ACCOUNT_PATH` (serta mount di `docker-compose.yml`) jika nama file berubah.
   4. **Restart container backend**:
      ```bash
      docker compose restart api
      ```
   5. **Bersihkan riwayat Git (jika sempat ter-commit)**:
      - Hapus file dari seluruh riwayat Git menggunakan `git filter-repo` atau BFG Repo-Cleaner, lalu force-push setelah key lama dicabut. **Ingat**: membersihkan riwayat Git saja tidak cukup — key lama **wajib** dihapus di Google Cloud Console.
   6. **Audit aktivitas**:
      - Periksa Cloud Audit Logs dan log backend untuk mendeteksi penggunaan tidak sah selama periode paparan.
