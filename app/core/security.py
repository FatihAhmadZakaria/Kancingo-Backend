"""Security middlewares and filename sanitization helpers."""

from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import PurePath

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.core.exceptions import build_error_payload
from app.core.logging import get_logger

logger = get_logger(__name__)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")


def sanitize_display_filename(filename: str | None) -> str:
    """Extract a safe display-only basename from user-supplied filename.

    Never use this return value to construct filesystem paths.
    """
    if not filename:
        return "evidence"
    # Strip both POSIX and Windows directory components
    normalized = filename.replace("\\", "/")
    basename = PurePath(normalized).name
    cleaned = _SAFE_FILENAME_RE.sub("_", basename).lstrip(".")
    if not cleaned:
        return "evidence"
    return cleaned[:180]


class SecurityMiddleware(BaseHTTPMiddleware):
    """Attach correlation ID, security headers, and enforce request timeout."""

    def __init__(self, app, *, request_timeout_seconds: float = 45.0) -> None:
        super().__init__(app)
        self._timeout = request_timeout_seconds

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id

        try:
            response = await asyncio.wait_for(call_next(request), timeout=self._timeout)
        except asyncio.TimeoutError:
            logger.warning(
                "Request timed out",
                extra={"path": request.url.path, "request_id": request_id},
            )
            response = JSONResponse(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                content=build_error_payload(
                    code="REQUEST_TIMEOUT",
                    message="Permintaan melebihi batas waktu pemrosesan.",
                ),
            )

        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        return response

