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
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code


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
) -> JSONResponse:
    req_id = _resolve_request_id(request)
    body = ErrorResponse(
        error_code=error_code,
        message=message,
        request_id=req_id,
    )
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(),
        headers={"X-Request-ID": req_id},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach sanitized exception handlers to the FastAPI application."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        logger.warning("Handled AppError code=%s status=%s", exc.error_code, exc.status_code)
        return _error_json(request, exc.status_code, exc.error_code, exc.message)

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
