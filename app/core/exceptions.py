"""Domain exceptions and centralized FastAPI error handlers."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger

logger = get_logger(__name__)


class AppException(Exception):
    """Base application error carrying a safe client-facing message and machine-readable code."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


class AuthenticationError(AppException):
    def __init__(
        self,
        code: str = "AUTHENTICATION_REQUIRED",
        message: str = "Autentikasi diperlukan atau tidak valid.",
    ) -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_401_UNAUTHORIZED)


class AuthorizationError(AppException):
    def __init__(
        self,
        code: str = "FORBIDDEN",
        message: str = "Anda tidak memiliki izin untuk mengakses sumber daya ini.",
    ) -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_403_FORBIDDEN)


class NotFoundError(AppException):
    def __init__(self, code: str = "NOT_FOUND", message: str = "Data tidak ditemukan.") -> None:
        super().__init__(code=code, message=message, status_code=status.HTTP_404_NOT_FOUND)


class ConflictError(AppException):
    def __init__(
        self,
        code: str = "CONFLICT",
        message: str = "Permintaan tidak dapat diproses karena konflik data.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_409_CONFLICT,
            details=details,
        )


class ValidationAppError(AppException):
    def __init__(
        self,
        code: str = "INVALID_REQUEST",
        message: str = "Permintaan yang dikirim tidak valid.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422),
            details=details,
        )


class PayloadTooLargeError(AppException):
    def __init__(
        self,
        code: str = "FILE_TOO_LARGE",
        message: str = "Ukuran file melebihi batas maksimum yang diizinkan.",
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=getattr(status, "HTTP_413_CONTENT_TOO_LARGE", 413),
        )


class UnsupportedMediaTypeError(AppException):
    def __init__(
        self,
        code: str = "UNSUPPORTED_MEDIA_TYPE",
        message: str = "Format file gambar tidak didukung. Gunakan JPEG, PNG, atau WebP.",
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        )


class RateLimitExceededError(AppException):
    def __init__(
        self,
        code: str = "RATE_LIMIT_EXCEEDED",
        message: str = "Batas kuota permintaan telah tercapai. Silakan coba lagi nanti.",
        retry_after_seconds: int | None = None,
    ) -> None:
        details = {"retry_after_seconds": retry_after_seconds} if retry_after_seconds else None
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            details=details,
        )


class AIProviderUnavailableError(AppException):
    def __init__(
        self,
        code: str = "AI_PROVIDER_UNAVAILABLE",
        message: str = "Layanan evaluasi AI sedang tidak tersedia. Silakan coba kembali.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            details=details,
        )


class AIProviderUnsupportedCapabilityError(AppException):
    def __init__(
        self,
        code: str = "AI_VISION_NOT_SUPPORTED",
        message: str = "Penyedia AI yang dikonfigurasi tidak mendukung verifikasi gambar multimodal.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            details=details,
        )


class AIInvalidResponseError(AppException):
    def __init__(
        self,
        code: str = "AI_INVALID_RESPONSE",
        message: str = "Respons layanan AI tidak valid. Permintaan tidak dapat disetujui.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_502_BAD_GATEWAY,
            details=details,
        )


class FirebaseInitializationError(AppException):
    def __init__(
        self,
        code: str = "FIREBASE_INIT_ERROR",
        message: str = "Konfigurasi kredensial Firebase tidak valid atau tidak ditemukan.",
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )


class FirebaseUnavailableError(AppException):
    def __init__(
        self,
        code: str = "FIREBASE_UNAVAILABLE",
        message: str = "Layanan autentikasi Firebase sedang mengalami gangguan. Silakan coba lagi.",
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )


def build_error_payload(
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    error_body: dict[str, Any] = {"code": code, "message": message}
    if details:
        error_body["details"] = details
    return {"success": False, "error": error_body}


def register_exception_handlers(app: FastAPI) -> None:
    """Attach standardized, non-leaking exception handlers."""

    @app.exception_handler(AppException)
    async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
        logger.warning(
            "Handled application exception",
            extra={
                "error_code": exc.code,
                "status_code": exc.status_code,
                "path": request.url.path,
                "request_id": getattr(request.state, "request_id", None),
            },
        )
        headers: dict[str, str] = {}
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS and exc.details:
            retry_after = exc.details.get("retry_after_seconds")
            if retry_after:
                headers["Retry-After"] = str(retry_after)
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(code=exc.code, message=exc.message, details=exc.details),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {
                "field": ".".join(str(loc) for loc in err.get("loc", [])),
                "message": err.get("msg", "Invalid value"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422),
            content=build_error_payload(
                code="INVALID_REQUEST",
                message="Permintaan yang dikirim tidak valid.",
                details={"fields": fields},
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code_map = {
            400: "BAD_REQUEST",
            401: "AUTHENTICATION_REQUIRED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            413: "FILE_TOO_LARGE",
            429: "RATE_LIMIT_EXCEEDED",
        }
        code = code_map.get(exc.status_code, "HTTP_ERROR")
        safe_message = (
            exc.detail
            if isinstance(exc.detail, str) and exc.status_code < 500
            else "Terjadi kesalahan saat memproses permintaan."
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(code=code, message=safe_message),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Unhandled server exception",
            exc_info=(type(exc), exc, exc.__traceback__),
            extra={
                "path": request.url.path,
                "request_id": getattr(request.state, "request_id", None),
            },
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=build_error_payload(
                code="INTERNAL_SERVER_ERROR",
                message="Terjadi kesalahan internal pada server.",
            ),
        )
