"""Firebase Admin SDK one-time initialization and ID token verification."""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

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


def _validate_service_account_file(cred_path: Path) -> None:
    """Verify the credential file exists and contains valid service account JSON structure.

    Never logs or includes file contents, private keys, or client emails in error messages.
    """
    if not cred_path.is_file():
        logger.error("Firebase service account credential file was not found.")
        raise FirebaseInitializationError(
            code="FIREBASE_CREDENTIAL_NOT_FOUND",
            message="File kredensial Firebase tidak ditemukan.",
        )

    try:
        raw_text = cred_path.read_text(encoding="utf-8")
        parsed = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.error("Firebase service account credential file is not valid JSON.")
        raise FirebaseInitializationError(
            code="FIREBASE_CREDENTIAL_INVALID",
            message="File kredensial Firebase tidak valid atau rusak.",
        ) from exc

    if not isinstance(parsed, dict):
        logger.error("Firebase service account credential JSON root is not an object.")
        raise FirebaseInitializationError(
            code="FIREBASE_CREDENTIAL_INVALID",
            message="Format kredensial Firebase tidak valid.",
        )

    if parsed.get("type") != "service_account":
        logger.error("Firebase credential JSON does not declare type 'service_account'.")
        raise FirebaseInitializationError(
            code="FIREBASE_CREDENTIAL_INVALID",
            message="Tipe kredensial Firebase tidak valid.",
        )

    for field in _REQUIRED_SERVICE_ACCOUNT_FIELDS:
        val = parsed.get(field)
        if not isinstance(val, str) or not val.strip():
            logger.error("Firebase service account credential JSON is missing required fields.")
            raise FirebaseInitializationError(
                code="FIREBASE_CREDENTIAL_INVALID",
                message="Struktur kredensial Firebase tidak lengkap.",
            )


def initialize_firebase_app(cred_path: Path) -> firebase_admin.App:
    """Initialize the default Firebase Admin SDK app exactly once (thread-safe)."""
    with _FIREBASE_INIT_LOCK:
        try:
            return firebase_admin.get_app()
        except ValueError:
            pass

        _validate_service_account_file(cred_path)

        try:
            cred = credentials.Certificate(str(cred_path))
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
        self._cred_path: Path = settings.resolved_firebase_service_account_path
        self._check_revoked: bool = settings.firebase_check_revoked
        self._app: firebase_admin.App | None = None

    @property
    def credential_path(self) -> Path:
        return self._cred_path

    def initialize(self) -> firebase_admin.App:
        """Ensure Firebase Admin SDK is initialized once and reuse the shared app instance."""
        if self._app is None:
            self._app = initialize_firebase_app(self._cred_path)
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
        """Verify Firebase ID token off the event loop."""
        return await asyncio.to_thread(self._verify_sync, id_token)
