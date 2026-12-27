"""Firebase Admin SDK initialization (Vercel env vars + local JSON fallback) and token verification."""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials
from firebase_admin import exceptions as firebase_exceptions

from app.core.config import Settings
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    FirebaseInitializationError,
    FirebaseUnavailableError,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

_FIREBASE_INIT_LOCK = threading.Lock()
_REQUIRED_SERVICE_ACCOUNT_FIELDS = ("type", "project_id", "private_key", "client_email")


@dataclass(frozen=True, slots=True)
class VerifiedFirebaseUser:
    """Verified identity extracted strictly from a Firebase ID Token."""

    uid: str
    email: str | None = None
    email_verified: bool = False


class TokenVerifierProtocol(Protocol):
    """Abstract protocol allowing clean mocking in unit tests."""

    async def verify_id_token(self, id_token: str) -> VerifiedFirebaseUser:
        ...


def normalize_private_key(raw_key: str) -> str:
    """Normalize escaped newlines in multiline PEM keys (common in Vercel & .env values)."""
    cleaned = raw_key.strip()
    if (cleaned.startswith('"') and cleaned.endswith('"')) or (
        cleaned.startswith("'") and cleaned.endswith("'")
    ):
        cleaned = cleaned[1:-1]
    return cleaned.replace("\\n", "\n")


def _validate_service_account_dict(parsed: Any) -> dict[str, Any]:
    """Validate service account dictionary without logging sensitive contents."""
    if not isinstance(parsed, dict):
        logger.error("Firebase service account credential root is not an object.")
        raise FirebaseInitializationError(
            code="FIREBASE_CREDENTIAL_INVALID",
            message="Format kredensial Firebase tidak valid.",
        )

    if parsed.get("type") != "service_account":
        logger.error("Firebase credential does not declare type 'service_account'.")
        raise FirebaseInitializationError(
            code="FIREBASE_CREDENTIAL_INVALID",
            message="Tipe kredensial Firebase tidak valid.",
        )

    normalized = dict(parsed)
    for field in _REQUIRED_SERVICE_ACCOUNT_FIELDS:
        val = normalized.get(field)
        if not isinstance(val, str) or not val.strip():
            logger.error("Firebase service account credential is missing required fields.")
            raise FirebaseInitializationError(
                code="FIREBASE_CREDENTIAL_INVALID",
                message="Struktur kredensial Firebase tidak lengkap.",
            )

    normalized["private_key"] = normalize_private_key(normalized["private_key"])
    return normalized


def build_credential_source(settings: Settings) -> dict[str, Any] | Path:
    """Resolve Firebase credentials in priority order:

    1. FIREBASE_SERVICE_ACCOUNT_JSON environment variable (single JSON string)
    2. FIREBASE_PROJECT_ID + FIREBASE_CLIENT_EMAIL + FIREBASE_PRIVATE_KEY (ideal for Vercel)
    3. FIREBASE_SERVICE_ACCOUNT_PATH local JSON file (local development fallback)
    """
    raw_json = settings.firebase_service_account_json.strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            logger.error("FIREBASE_SERVICE_ACCOUNT_JSON is not valid JSON.")
            raise FirebaseInitializationError(
                code="FIREBASE_CREDENTIAL_INVALID",
                message="Kredensial JSON Firebase pada environment tidak valid.",
            ) from exc
        return _validate_service_account_dict(parsed)

    project_id = settings.firebase_project_id.strip()
    client_email = settings.firebase_client_email.strip()
    private_key = settings.firebase_private_key.strip()
    if project_id or client_email or private_key:
        if not (project_id and client_email and private_key):
            logger.error("Incomplete Firebase environment variables provided.")
            raise FirebaseInitializationError(
                code="FIREBASE_CREDENTIAL_INVALID",
                message="Variabel environment Firebase tidak lengkap.",
            )
        return _validate_service_account_dict(
            {
                "type": "service_account",
                "project_id": project_id,
                "client_email": client_email,
                "private_key": private_key,
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        )

    cred_path = settings.resolved_firebase_service_account_path
    if not cred_path.is_file():
        logger.error("Firebase service account credential file was not found.")
        raise FirebaseInitializationError(
            code="FIREBASE_CREDENTIAL_NOT_FOUND",
            message="Kredensial Firebase tidak ditemukan.",
        )

    try:
        file_parsed = json.loads(cred_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.error("Firebase service account credential file is not valid JSON.")
        raise FirebaseInitializationError(
            code="FIREBASE_CREDENTIAL_INVALID",
            message="File kredensial Firebase tidak valid atau rusak.",
        ) from exc

    _validate_service_account_dict(file_parsed)
    return cred_path


def initialize_firebase_app(credential_source: dict[str, Any] | Path) -> firebase_admin.App:
    """Initialize the default Firebase Admin SDK app exactly once (thread-safe)."""
    with _FIREBASE_INIT_LOCK:
        try:
            return firebase_admin.get_app()
        except ValueError:
            pass

        if isinstance(credential_source, Path):
            if not credential_source.is_file():
                logger.error("Firebase service account credential file was not found.")
                raise FirebaseInitializationError(
                    code="FIREBASE_CREDENTIAL_NOT_FOUND",
                    message="Kredensial Firebase tidak ditemukan.",
                )
            try:
                file_parsed = json.loads(credential_source.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                logger.error("Firebase service account credential file is not valid JSON.")
                raise FirebaseInitializationError(
                    code="FIREBASE_CREDENTIAL_INVALID",
                    message="File kredensial Firebase tidak valid atau rusak.",
                ) from exc
            _validate_service_account_dict(file_parsed)
            cert_arg: Any = str(credential_source)
        else:
            cert_arg = _validate_service_account_dict(credential_source)

        try:
            cred = credentials.Certificate(cert_arg)
            app = firebase_admin.initialize_app(cred)
        except Exception as exc:
            logger.error(
                "Firebase Admin SDK failed to initialize with the configured credential.",
                extra={"exception_type": type(exc).__name__},
            )
            raise FirebaseInitializationError(
                code="FIREBASE_CREDENTIAL_INVALID",
                message="Kredensial Firebase tidak dapat digunakan untuk inisialisasi.",
            ) from exc

        logger.info("Firebase Admin SDK initialized successfully.")
        return app


class FirebaseTokenVerifier:
    """Verifies Firebase ID Tokens using a single shared Firebase Admin SDK instance."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._check_revoked: bool = settings.firebase_check_revoked
        self._app: firebase_admin.App | None = None

    def initialize(self) -> firebase_admin.App:
        """Ensure Firebase Admin SDK is initialized once and reuse the shared app instance."""
        if self._app is None:
            source = build_credential_source(self._settings)
            self._app = initialize_firebase_app(source)
        return self._app

    def _verify_sync(self, id_token: str) -> VerifiedFirebaseUser:
        app = self.initialize()
        try:
            decoded = firebase_auth.verify_id_token(
                id_token,
                app=app,
                check_revoked=self._check_revoked,
            )
        except firebase_auth.ExpiredIdTokenError as exc:
            logger.info("Rejected expired Firebase ID token.")
            raise AuthenticationError(
                code="TOKEN_EXPIRED",
                message="Token autentikasi telah kedaluwarsa.",
            ) from exc
        except firebase_auth.RevokedIdTokenError as exc:
            logger.warning("Rejected revoked Firebase ID token.")
            raise AuthenticationError(
                code="TOKEN_REVOKED",
                message="Token autentikasi telah dicabut.",
            ) from exc
        except firebase_auth.UserDisabledError as exc:
            logger.warning("Rejected Firebase token for disabled user.")
            raise AuthorizationError(
                code="USER_DISABLED",
                message="Akun pengguna telah dinonaktifkan.",
            ) from exc
        except (firebase_auth.InvalidIdTokenError, ValueError) as exc:
            logger.info("Rejected invalid Firebase ID token.")
            raise AuthenticationError(
                code="INVALID_TOKEN",
                message="Token autentikasi tidak valid.",
            ) from exc
        except (
            firebase_auth.CertificateFetchError,
            firebase_exceptions.FirebaseError,
            ConnectionError,
            TimeoutError,
            OSError,
        ) as exc:
            logger.error(
                "Firebase authentication service unavailable.",
                extra={"exception_type": type(exc).__name__},
            )
            raise FirebaseUnavailableError() from exc
        except Exception as exc:
            logger.error(
                "Unexpected error while verifying Firebase ID token.",
                extra={"exception_type": type(exc).__name__},
            )
            raise FirebaseUnavailableError() from exc

        if not isinstance(decoded, dict):
            raise AuthenticationError(
                code="INVALID_TOKEN",
                message="Token autentikasi tidak valid.",
            )

        uid = decoded.get("uid") or decoded.get("sub")
        if not isinstance(uid, str) or not uid.strip():
            raise AuthenticationError(
                code="INVALID_TOKEN",
                message="Token autentikasi tidak mengandung identitas pengguna yang valid.",
            )

        return VerifiedFirebaseUser(
            uid=uid.strip(),
            email=decoded.get("email"),
            email_verified=bool(decoded.get("email_verified", False)),
        )

    async def verify_id_token(self, id_token: str) -> VerifiedFirebaseUser:
        """Verify Firebase ID token off the asyncio event loop."""
        return await asyncio.to_thread(self._verify_sync, id_token)
