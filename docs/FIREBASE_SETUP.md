# Panduan Konfigurasi Firebase Authentication (Lokal & Vercel)

Dokumen ini menjelaskan cara mengonfigurasi kredensial **Firebase Admin SDK** pada `Kancingo-Backend` secara aman untuk pengembangan lokal di Windows maupun deployment serverless di **Vercel**.

---

## 1. Prioritas Pembacaan Kredensial (`app/auth/firebase.py`)

Backend membaca kredensial Firebase berdasarkan urutan prioritas berikut:

1. **`FIREBASE_SERVICE_ACCOUNT_JSON`** (satu variabel environment berisi seluruh JSON Service Account).
2. **`FIREBASE_PROJECT_ID` + `FIREBASE_CLIENT_EMAIL` + `FIREBASE_PRIVATE_KEY`** *(direkomendasikan untuk Vercel)*.
3. **`FIREBASE_SERVICE_ACCOUNT_PATH`** *(fallback file JSON lokal untuk pengembangan di Windows/macOS/Linux; path selalu di-resolve relatif terhadap root proyek)*.

---

## 2. Konfigurasi untuk Vercel (Produksi)

1. Unduh file Service Account JSON dari **Firebase Console → Project Settings → Service accounts → Generate new private key**.
2. Buka file JSON tersebut secara lokal dan salin 3 nilai berikut ke **Vercel → Project Settings → Environment Variables**:
   - `FIREBASE_PROJECT_ID` ← nilai `project_id`
   - `FIREBASE_CLIENT_EMAIL` ← nilai `client_email`
   - `FIREBASE_PRIVATE_KEY` ← nilai `private_key` (biarkan `\n` tetap berupa `\n` atau multiline; fungsi `normalize_private_key()` di backend menangani keduanya secara otomatis).
3. Aktifkan `FIREBASE_CHECK_REVOKED=true` di environment produksi agar token dari sesi yang dicabut/logout segera ditolak.

---

## 3. Konfigurasi untuk Pengembangan Lokal (Windows)

1. Letakkan file JSON Service Account di root proyek:
   `X:\Kancingo\Kancingo-backend\kancingo-firebase-adminsdk-fbsvc-884ae514f2.json`
2. Pastikan `.env` memiliki:
   ```env
   FIREBASE_SERVICE_ACCOUNT_PATH=./kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
   FIREBASE_CHECK_REVOKED=false
   ```
3. **JANGAN PERNAH** melakukan commit file `.json` kredensial atau `.env` ke Git (keduanya sudah dilindungi di `.gitignore`).

---

## 4. Kontrak Autentikasi Android → Backend

- **Guest Mode**: Pengguna tamu bekerja 100% offline di perangkat Android dan tidak perlu menghubungi backend.
- **Pengguna Terautentikasi** (Email/Password & Google Sign-In):
  - Android mengambil **Firebase ID Token** (`FirebaseUser.getIdToken(false)`) dan mengirimkannya pada header:
    ```http
    Authorization: Bearer <FIREBASE_ID_TOKEN>
    ```
  - Backend memverifikasi tanda tangan kriptografi token lewat Firebase Admin SDK, mengekstrak `firebase_uid`, dan otomatis membuat/mengambil baris `users` tanpa pernah mempercayai UID yang dikirim klien.
  - Jika terjadi `401 TOKEN_EXPIRED`, klien Android otomatis melakukan 1x `getIdToken(true)` lalu mengulangi request.
