"""Domain errors and their HTTP mapping.

The ledger raises these; it never imports FastAPI. `install_error_handlers` turns
them (and framework errors) into one shape: {"error": {"code", "message"}}.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


def error_body(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, **extra}}


class DomainError(Exception):
    status_code = 400
    code = "domain_error"
    message = "Request could not be completed."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        self.message = message or self.message

    def to_body(self) -> dict[str, Any]:
        return error_body(self.code, self.message)


class AccountNotFoundError(DomainError):
    status_code, code, message = 404, "account_not_found", "Account not found."


class TransactionNotFoundError(DomainError):
    status_code, code, message = 404, "transaction_not_found", "Transaction not found."


class InsufficientFundsError(DomainError):
    status_code, code, message = 422, "insufficient_funds", "Insufficient funds."


class SameAccountError(DomainError):
    status_code, code, message = 422, "same_account", "Cannot transfer to the same account."


class AlreadyReversedError(DomainError):
    status_code, code, message = 409, "already_reversed", "Transaction was already reversed."


class CannotReverseReversalError(DomainError):
    status_code, code, message = 409, "cannot_reverse_reversal", "A reversal cannot be reversed."


class InvalidCursorError(DomainError):
    status_code, code, message = 400, "invalid_cursor", "Cursor is invalid."


class IdempotencyKeyRequiredError(DomainError):
    status_code, code = 400, "idempotency_key_required"
    message = "The Idempotency-Key header is required (1-255 characters)."


class IdempotencyKeyReusedError(DomainError):
    status_code, code = 422, "idempotency_key_reused"
    message = "This Idempotency-Key was already used with a different request body."


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(exc.to_body(), status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()
        ]
        body = error_body("validation_error", "Request validation failed.", details=details)
        return JSONResponse(body, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return JSONResponse(error_body(code, str(exc.detail)), status_code=exc.status_code)
