# Laporan Integrasi End-to-End Android Kancingo — Firebase Auth — FastAPI — PostgreSQL

- **Tanggal Laporan**: 2026-12-23
- **Proyek Backend**: `c:\Users\NOSVERATU\Documents\Proyek\Kancingo-Backend`
- **Proyek Android**: `C:\Users\NOSVERATU\AndroidStudioProjects\Kancingo`
- **Lingkungan Pengujian**:
  - Laptop Windows 10 (`10.0.19045`), Python 3.15.2 (`.venv`), PostgreSQL `19.0` (`postgresql-x64-19`), FastAPI (`uvicorn` pada port `8000`), Alembic revisi `20261215_0001 (head)`
  - Perangkat Android Fisik: `AIV89HSGBQO7JZRW` (terhubung via USB `adb reverse tcp:8000 tcp:8000`)

---

## 1. Ringkasan Hasil

Integrasi autentikasi end-to-end dari aplikasi Android fisik **Kancingo** ke backend **FastAPI** dan **PostgreSQL 19** melalui **Firebase Authentication + Firebase Admin SDK** telah **berhasil diimplementasikan dan terverifikasi secara nyata**.

| Area | Status | Ringkasan Bukti Aktual |
| --- | --- | --- |
| Sinkronisasi `GET /api/v1/users/me` dari HP Fisik | **PASS** | Perangkat fisik `AIV89HSGBQO7JZRW` menerima respons `200 OK` dengan ID Token Firebase asli dan menampilkan **Backend Policy Limits** pada halaman Home |
| Persistensi Referensi User di PostgreSQL 19 | **PASS** | Pemeriksaan tabel `users` pada database `kancingo`: `USERS_TOTAL=2, DISTINCT_FIREBASE_UIDS=2` (terbentuk otomatis dari token terverifikasi, tanpa duplikasi `firebase_uid`) |
| Kesehatan Backend & Migrasi Database | **PASS** | `GET /api/v1/health/ready` mengembalikan `"status": "ready"`, `"database": "connected"`; Alembic berada di `20261215_0001 (head)` |
| Unit Test Backend (`pytest`) | **PASS** | `32 passed` (0 failed, 2.10s) |
| Build & Unit Test Android (`Gradle`) | **PASS** | `:app:assembleDebug` `BUILD SUCCESSFUL`; `:app:testDebugUnitTest` **15 passed, 0 failures, 0 errors, 0 skipped** |
| Keamanan Kredensial & Log | **PASS** | Tidak ada `Log.*`/`println`/`HttpLoggingInterceptor` di `app/src/main/java` Android; tidak ada token/private key dicetak atau disimpan ke SharedPreferences/Git |
| Verifikasi Produksi HTTPS / VPS / Docker | **BLOCKED** | Backend masih berjalan lokal di Windows 10; Docker tidak terpasang di mesin lokal dan deployment VPS belum dilakukan |

---

## 2. Arsitektur Alur yang Sudah Berjalan

```text
[HP Fisik Android (Kancingo)]
   1. Login Email / Register Email / Google Sign-In / Pemulihan Sesi
      └── Firebase Android SDK → memperoleh Firebase ID Token (bukan UID)
   2. HTTP GET http://127.0.0.1:8000/api/v1/users/me
      Header: Authorization: Bearer <FIREBASE_ID_TOKEN>
      (diteruskan via USB: adb reverse tcp:8000 tcp:8000)
          │
          ▼
[FastAPI Backend Lokal (Windows 10, port 8000)]
   3. Firebase Admin SDK memverifikasi ID Token → ekstrak firebase_uid
   4. UserRepository.get_or_create_by_firebase_uid(firebase_uid)
          │
          ▼
[PostgreSQL 19 Lokal (database: kancingo)]
   5. Simpan/ambil referensi user di tabel `users` (unik per firebase_uid)
          │
          ▼
[Respons JSON 200 OK → Android BackendSessionStore → HomeActivity]
   6. Menyimpan `id`, `firebase_uid`, `created_at`, `updated_at`, dan `policy_limits`
      di memori sesi aplikasi lalu menavigasi ke HomeActivity
```

### Pembagian Data (Tetap Terjaga)
- **Firebase**: identitas, profil (`displayName`, `email`, provider), dan preferensi pengguna.
- **PostgreSQL**: referensi akun (`users`), permintaan pengecualian (`exception_requests`), metadata bukti (`evidence_photos`), dan log penggunaan AI (`ai_usage_logs`).
- **Android**: Time Bank dan saldo waktu lokal (tidak dipindahkan ke PostgreSQL).

---

## 3. Daftar Perubahan yang Diimplementasikan pada Proyek Android

Kode backend di `Kancingo-Backend` **tidak diubah** (tetap bersih di `git status`); seluruh perubahan kode berada di proyek Android `C:\Users\NOSVERATU\AndroidStudioProjects\Kancingo`:

### File Baru
- `app/src/main/java/com/kancingo/app/data/session/BackendSessionStore.kt` — penyimpanan in-memory `UserMeDto` (`id`, `firebase_uid`, `created_at`, `updated_at`, `policy_limits`) untuk sesi aktif; dibersihkan saat logout dan tidak pernah menyimpan password maupun ID Token.

### File yang Diubah
- `app/build.gradle.kts` — pembacaan `KANCINGO_DEBUG_BASE_URL`, `KANCINGO_RELEASE_BASE_URL`, dan `KANCINGO_GOOGLE_WEB_CLIENT_ID` dari Gradle property atau `local.properties` dengan default debug `http://127.0.0.1:8000/` (siap untuk perangkat fisik via `adb reverse`, tidak mengasumsikan `10.0.2.2`).
- `app/src/debug/res/xml/network_security_config.xml` — mengizinkan cleartext HTTP **khusus build `debug`** (agar perangkat fisik dapat terhubung ke `127.0.0.1` via USB maupun IP LAN laptop); build `release` tetap memaksa HTTPS penuh.
- `app/src/main/java/com/kancingo/app/data/remote/BackendResult.kt` & `BackendUserRepository.kt` — penanganan terstruktur untuk HTTP `200`, `401` (dengan 1x auto-refresh `getIdToken(true)`), `403`, `500`, `503`, `SocketTimeoutException` (`Timeout`), `ConnectException` (`BackendOffline`), dan `IOException` (`NetworkError`).
- `app/src/main/java/com/kancingo/app/ui/auth/AuthMode.kt`, `AuthUiState.kt`, `AuthViewModel.kt`, `AuthViewModelFactory.kt` — integrasi sinkronisasi `/api/v1/users/me` pada login email, register email, Google Sign-In, dan pemulihan sesi; deduplikasi request (`syncingUid` + cache `BackendSessionStore`); mempertahankan sesi Firebase saat backend gagal dan menyediakan `retryBackendSync()`.
- `app/src/main/java/com/kancingo/app/ui/auth/MainActivity.kt` & `app/src/main/res/layout/activity_main.xml` — navigasi ke `HomeActivity` hanya setelah sinkronisasi backend berhasil (`isReadyForHome == true`), serta overlay `backendSyncContainer` (tersembunyi saat belum login sehingga desain Login/Register tidak berubah) dengan tombol **Try Again** dan **Logout**.
- `app/src/main/java/com/kancingo/app/ui/home/HomeUiState.kt`, `HomeViewModel.kt`, `HomeViewModelFactory.kt`, `HomeActivity.kt`, `app/src/main/res/layout/activity_home.xml`, & `strings.xml` — menampilkan ringkasan `policy_limits` dari `BackendSessionStore` tanpa request berulang dan membersihkan sesi backend saat logout.
- Unit test yang diperbarui: `BackendUserRepositoryTest.kt`, `AuthViewModelTest.kt`, `HomeViewModelTest.kt`.

---

## 4. Bukti Verifikasi Aktual

### A. Verifikasi Live End-to-End (HP Fisik + FastAPI + PostgreSQL 19)
- **PostgreSQL 19**: service `postgresql-x64-19` aktif pada port `5432`; migrasi Alembic berada di `20261215_0001 (head)`.
- **Readiness Endpoint** (`GET http://127.0.0.1:8000/api/v1/health/ready`):
  ```json
  {"success":true,"data":{"status":"ready","database":"connected","ai_provider":"gemini","timestamp":"2026-12-23T04:34:13.339628+00:00"},"message":"Layanan siap menerima permintaan."}
  ```
- **Tabel `users` PostgreSQL setelah uji dari HP fisik**:
  ```text
  USERS_TOTAL=2, DISTINCT_FIREBASE_UIDS=2
  ```
- **Tampilan pada HP Fisik (`AIV89HSGBQO7JZRW`)**: kartu **Backend Policy Limits** tampil di `HomeActivity` setelah autentikasi Firebase, membuktikan respons `200 OK` dari `/api/v1/users/me` diterima dan diparsing oleh aplikasi Android.

### B. Pengujian Otomatis Backend (`pytest`)
Perintah:
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```
Hasil:
```text
32 passed in 2.10s
```

### C. Build & Pengujian Otomatis Android (`Gradle`)
Perintah:
```powershell
.\gradlew.bat testDebugUnitTest assembleDebug --console=plain
```
Hasil:
- `:app:assembleDebug` → **BUILD SUCCESSFUL**
- `:app:testDebugUnitTest` → **15 passed, 0 failures, 0 errors, 0 skipped**:
  - `com.example.kancingo.ExampleUnitTest`: 1 passed
  - `com.kancingo.app.auth.AuthRepositoryTest`: 6 passed
  - `com.kancingo.app.data.remote.BackendUserRepositoryTest`: 4 passed (Retrofit + `MockWebServer`: 200, 401 + 1x force-refresh, 403, 500, 503, timeout, backend offline, signed-out guard)
  - `com.kancingo.app.ui.auth.AuthViewModelTest`: 3 passed (pemulihan sesi + 1x sync, register/login email + deduplikasi + logout clear, Google Sign-In + backend offline mempertahankan sesi Firebase + retry berhasil)
  - `com.kancingo.app.ui.home.HomeViewModelTest`: 1 passed (reuse `BackendSessionStore` tanpa request duplikat + clear saat logout)

---

## 5. Catatan Operasional & Item yang Belum Diuji Secara Live

1. **`adb reverse` perlu dijalankan ulang jika kabel USB dicabut/disambung kembali**:
   - Pada pengecekan terakhir (`11:34 WIB`), perangkat `AIV89HSGBQO7JZRW` masih terdeteksi tetapi daftar `adb reverse --list` sudah kosong (reset otomatis saat koneksi USB terputus/reconnect). Jalankan ulang:
     ```cmd
     adb reverse tcp:8000 tcp:8000
     ```
     atau gunakan IP LAN laptop melalui `KANCINGO_DEBUG_BASE_URL` di `local.properties`.
2. **Skenario kegagalan di perangkat fisik (teruji otomatis di unit test, opsional verifikasi manual di HP)**:
   - Mematikan `uvicorn` sementara untuk melihat layar **"Could not reach server"** + tombol **Try Again** langsung di layar HP fisik, serta mematikan Wi-Fi/data seluler saat membuka aplikasi.
3. **Deployment Produksi (VPS, Docker, HTTPS)**:
   - Belum diuji karena backend saat ini masih berjalan lokal di Windows 10 dan Docker tidak terpasang di mesin lokal. Sebelum rilis produksi, wajib mengatur `KANCINGO_RELEASE_BASE_URL` ke domain HTTPS produksi dan mengaktifkan `FIREBASE_CHECK_REVOKED=true` di `.env` produksi.
