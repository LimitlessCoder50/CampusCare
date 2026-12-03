"""Domain exceptions and unified FastAPI JSON error handlers."""

import logging
from typing import Any
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

_error_logger = logging.getLogger("campuscare.errors")


class AppError(Exception):
    """Base domain exception mapped consistently to HTTP JSON responses."""

    status_code: int = 400
    code: str = "BAD_REQUEST"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details


class AuthenticationError(AppError):
    status_code = 401
    code = "AUTHENTICATION_FAILED"


class AuthorizationError(AppError):
    status_code = 403
    code = "FORBIDDEN"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"


class ValidationError(AppError):
    status_code = 422
    code = "VALIDATION_ERROR"


class RateLimitError(AppError):
    status_code = 429
    code = "RATE_LIMITED"


class ExternalServiceError(AppError):
    status_code = 502
    code = "EXTERNAL_SERVICE_ERROR"


def register_exception_handlers(app: FastAPI) -> None:
    """Attach uniform JSON error handlers to the FastAPI instance."""

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.message,
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                },
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        first_msg = "Invalid request input."
        if errors:
            first = errors[0]
            loc = ".".join(str(part) for part in first.get("loc", []) if part != "body")
            msg = first.get("msg", "Invalid value")
            first_msg = f"{loc}: {msg}" if loc else msg

        return JSONResponse(
            status_code=422,
            content={
                "detail": first_msg,
                "error": {
                    "code": "REQUEST_VALIDATION_ERROR",
                    "message": first_msg,
                    "details": jsonable_encoder(errors),
                },
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        _error_logger.exception(
            "Unhandled server exception on %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
        )
        generic_msg = "An unexpected internal error occurred."
        return JSONResponse(
            status_code=500,
            content={
                "detail": generic_msg,
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": generic_msg,
                    "details": None,
                },
            },
        )
