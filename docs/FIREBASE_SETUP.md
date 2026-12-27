# Panduan Konfigurasi Firebase Authentication (Vercel & Lokal)

Dokumen ini menjelaskan konfigurasi **Firebase Admin SDK** pada `Kancingo-Backend` (v2.0.0) untuk deployment produksi di **Vercel** dan pengembangan lokal di **Windows**.

---

## 1. Prioritas Pembacaan Kredensial (`app/auth/firebase.py`)

Backend membaca kredensial Firebase Admin SDK dalam urutan prioritas berikut:

1. **`FIREBASE_SERVICE_ACCOUNT_JSON`** — satu environment variable berisi JSON lengkap Service Account.
2. **`FIREBASE_PROJECT_ID` + `FIREBASE_CLIENT_EMAIL` + `FIREBASE_PRIVATE_KEY`** *(aktif digunakan di produksi Vercel)*.
3. **`FIREBASE_SERVICE_ACCOUNT_PATH`** — *fallback* file JSON lokal untuk pengembangan di Windows (path selalu di-resolve relatif terhadap root proyek, bukan direktori terminal).

Fungsi `normalize_private_key()` secara otomatis menormalisasi karakter `\n` yang di-escape maupun string PEM *multiline* agar bekerja mulus di Vercel dan `.env` lokal.

---

## 2. Konfigurasi Produksi di Vercel (Aktif)

Variabel yang dikonfigurasi pada project Vercel `kancingo-backend` (**Project Settings → Environment Variables**, target `Production` & `Preview`):

| Key | Tipe | Sumber Nilai (dari JSON Service Account Firebase) |
| --- | --- | --- |
| `FIREBASE_PROJECT_ID` | Plain | `project_id` (`kancingo`) |
| `FIREBASE_CLIENT_EMAIL` | Encrypted | `client_email` (`firebase-adminsdk-...@kancingo.iam.gserviceaccount.com`) |
| `FIREBASE_PRIVATE_KEY` | Encrypted | `private_key` (lengkap dari `-----BEGIN PRIVATE KEY-----` hingga `-----END PRIVATE KEY-----`) |
| `FIREBASE_CHECK_REVOKED` | Plain | `true` (menolak token sesi yang telah dicabut/logout di produksi) |

---

## 3. Konfigurasi Pengembangan Lokal (Windows)

1. Unduh Service Account JSON dari **Firebase Console → Project Settings → Service accounts → Generate new private key**.
2. Letakkan di root proyek dengan nama `kancingo-firebase-adminsdk-fbsvc-884ae514f2.json`.
3. Pastikan `.env` memuat:
   ```env
   FIREBASE_SERVICE_ACCOUNT_PATH=./kancingo-firebase-adminsdk-fbsvc-884ae514f2.json
   FIREBASE_CHECK_REVOKED=false
   ```
4. **Jangan pernah commit** file `.json` kredensial atau `.env` ke Git (keduanya sudah dilindungi di `.gitignore`).

---

## 4. Kontrak Autentikasi & Catatan Android Multi-Perangkat

- **Guest Mode**: Pengguna tamu bekerja 100% offline di perangkat Android dan tidak memanggil endpoint backend.
- **Autentikasi Bearer Token**: Aplikasi Android mengirim Firebase ID Token pada setiap request terautentikasi:
  ```http
  Authorization: Bearer <FIREBASE_ID_TOKEN>
  ```
  Backend memverifikasi tanda tangan kriptografi token, mengekstrak `firebase_uid`, dan otomatis membuat/mengambil baris `users` di Neon PostgreSQL tanpa pernah mempercayai UID dari input klien.
- **Google Sign-In di Banyak Mesin Development (Laptop / PC)**: Setiap mesin memiliki `debug.keystore` dengan fingerprint **SHA-1** berbeda. Pastikan SHA-1 setiap mesin development didaftarkan di **Firebase Console → Project Settings → Your apps (`com.kancingo.app`) → Add fingerprint**, lalu perbarui `app/google-services.json` di proyek Android agar Google Credential Manager tidak menolak login.
