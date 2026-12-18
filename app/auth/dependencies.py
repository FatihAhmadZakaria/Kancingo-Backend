"""FastAPI dependencies for Firebase Bearer authentication and backend User resolution."""

from __future__ import annotations

from fastapi import Depends, Header, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.firebase import FirebaseTokenVerifier, TokenVerifierProtocol, VerifiedFirebaseUser
from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError
from app.database.session import get_db_session
from app.models.user import User
from app.repositories.user_repository import UserRepository

_bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="FirebaseBearerAuth",
    description="Firebase ID Token pada header Authorization: Bearer <firebase_id_token>",
)


def get_token_verifier(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> TokenVerifierProtocol:
    """Resolve app-scoped Firebase token verifier (initialized once per app lifecycle)."""
    verifier = getattr(request.app.state, "token_verifier", None)
    if verifier is None:
        verifier = FirebaseTokenVerifier(settings)
        request.app.state.token_verifier = verifier
    return verifier


def _extract_bearer_token(
    authorization: str | None,
    credentials: HTTPAuthorizationCredentials | None,
) -> str:
    if not authorization:
        raise AuthenticationError(
            code="MISSING_TOKEN",
            message="Header Authorization dengan Bearer token wajib disertakan.",
        )

    parts = authorization.strip().split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AuthenticationError(
            code="INVALID_AUTH_HEADER",
            message="Format header Authorization tidak valid. Gunakan 'Bearer <token>'.",
        )

    if credentials is not None and credentials.credentials.strip():
        return credentials.credentials.strip()
    return parts[1].strip()


async def get_verified_firebase_user(
    authorization: str | None = Header(default=None, alias="Authorization", include_in_schema=False),
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer_scheme),
    verifier: TokenVerifierProtocol = Depends(get_token_verifier),
) -> VerifiedFirebaseUser:
    """Verify the Bearer Firebase ID token and return trusted Firebase identity."""
    token = _extract_bearer_token(authorization, credentials)
    return await verifier.verify_id_token(token)


async def get_current_user(
    firebase_user: VerifiedFirebaseUser = Depends(get_verified_firebase_user),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    """Resolve or lazily create the backend User reference for the verified Firebase UID.

    Never trusts any client-supplied UID from request body, query params, or custom headers.
    """
    repo = UserRepository(session)
    return await repo.get_or_create_by_firebase_uid(firebase_user.uid)
