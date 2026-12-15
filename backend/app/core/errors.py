"""Application exception hierarchy and sanitized global error handlers."""

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend.app.core.logging import request_id_ctx
from backend.app.schemas.errors import ErrorResponse

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Base application error carrying safe client-facing metadata."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code: str = "APPLICATION_ERROR",
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.headers = headers or {}


class ConfigurationError(AppError):
    """Raised when required application configuration is invalid."""

    def __init__(self, message: str = "Application configuration is invalid.") -> None:
        super().__init__(
            message,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error_code="CONFIGURATION_ERROR",
        )


class DependencyUnavailableError(AppError):
    """Raised when a backing service fails readiness or availability checks."""

    def __init__(self, message: str = "Required backing service is unavailable.") -> None:
        super().__init__(
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="DEPENDENCY_UNAVAILABLE",
        )


class BadRequestError(AppError):
    def __init__(self, message: str, *, error_code: str = "BAD_REQUEST") -> None:
        super().__init__(message, status_code=status.HTTP_400_BAD_REQUEST, error_code=error_code)


class UnauthorizedError(AppError):
    def __init__(
        self,
        message: str = "Valid session credentials are required.",
        *,
        error_code: str = "UNAUTHORIZED",
    ) -> None:
        super().__init__(message, status_code=status.HTTP_401_UNAUTHORIZED, error_code=error_code)


class ForbiddenError(AppError):
    def __init__(
        self, message: str = "Request forbidden.", *, error_code: str = "FORBIDDEN"
    ) -> None:
        super().__init__(message, status_code=status.HTTP_403_FORBIDDEN, error_code=error_code)


class NotFoundError(AppError):
    def __init__(
        self, message: str = "Resource not found.", *, error_code: str = "NOT_FOUND"
    ) -> None:
        super().__init__(message, status_code=status.HTTP_404_NOT_FOUND, error_code=error_code)


class ConflictError(AppError):
    def __init__(self, message: str, *, error_code: str = "CONFLICT") -> None:
        super().__init__(message, status_code=status.HTTP_409_CONFLICT, error_code=error_code)


class PayloadTooLargeError(AppError):
    def __init__(self, message: str, *, error_code: str = "PAYLOAD_TOO_LARGE") -> None:
        super().__init__(
            message, status_code=status.HTTP_413_CONTENT_TOO_LARGE, error_code=error_code
        )


class UnsupportedMediaTypeError(AppError):
    def __init__(self, message: str, *, error_code: str = "UNSUPPORTED_MEDIA_TYPE") -> None:
        super().__init__(
            message, status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, error_code=error_code
        )


class UnprocessableEntityError(AppError):
    def __init__(self, message: str, *, error_code: str = "UNPROCESSABLE_DOCUMENT") -> None:
        super().__init__(
            message, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, error_code=error_code
        )


class RateLimitError(AppError):
    def __init__(
        self,
        message: str = "Too many requests. Please retry later.",
        *,
        retry_after_seconds: int = 60,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            error_code="RATE_LIMIT_EXCEEDED",
            headers={"Retry-After": str(max(1, retry_after_seconds))},
        )


class ServiceBusyError(AppError):
    def __init__(
        self, message: str = "Ingestion capacity is currently busy. Please retry shortly."
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="INGESTION_BUSY",
            headers={"Retry-After": "5"},
        )


class GatewayTimeoutError(AppError):
    def __init__(
        self,
        message: str = "Document parsing exceeded the time limit.",
        *,
        error_code: str = "PARSER_TIMEOUT",
    ) -> None:
        super().__init__(
            message, status_code=status.HTTP_504_GATEWAY_TIMEOUT, error_code=error_code
        )


def _resolve_request_id(request: Request) -> str:
    state_request_id = getattr(request.state, "request_id", None)
    if isinstance(state_request_id, str) and state_request_id:
        return state_request_id
    return request_id_ctx.get()


def _error_json(
    request: Request,
    status_code: int,
    error_code: str,
    message: str,
    extra_headers: dict[str, str] | None = None,
) -> JSONResponse:
    req_id = _resolve_request_id(request)
    body = ErrorResponse(
        error_code=error_code,
        message=message,
        request_id=req_id,
    )
    headers = {"X-Request-ID": req_id}
    if extra_headers:
        headers.update(extra_headers)
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach sanitized exception handlers to the FastAPI application."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        logger.warning("Handled AppError code=%s status=%s", exc.error_code, exc.status_code)
        return _error_json(request, exc.status_code, exc.error_code, exc.message, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        fields = [
            ".".join(str(part) for part in err.get("loc", ()))
            for err in exc.errors()
            if err.get("loc")
        ]
        summary = (
            f"Request validation failed for fields: {', '.join(fields)}."
            if fields
            else "Request validation failed."
        )
        return _error_json(
            request,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            summary,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # Log exception type only so raw exception messages cannot leak credentials or DSNs.
        logger.error("Unhandled server exception type=%s", type(exc).__name__)
        return _error_json(
            request,
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "An internal error occurred.",
        )
