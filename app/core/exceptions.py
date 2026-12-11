"""Exception aplikasi dan handler respons error seragam sesuai API_CONTRACT.md."""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class AppError(Exception):
    """Exception standar untuk error bisnis/otentikasi yang terkontrol."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        code: str = "BAD_REQUEST",
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.errors = errors or []
        super().__init__(detail)


def register_exception_handlers(app: FastAPI) -> None:
    """Mendaftarkan seluruh handler error global pada instance FastAPI."""

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.detail,
                "code": exc.code,
                "errors": exc.errors,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        formatted_errors = []
        for err in exc.errors():
            # Mengubah tuple lokasi Pydantic (misal: ('body', 'items', 0, 'quantity'))
            # menjadi string field yang mudah dibaca: 'items.0.quantity'
            loc_parts = [str(part) for part in err.get("loc", []) if part != "body"]
            formatted_errors.append(
                {
                    "field": ".".join(loc_parts) if loc_parts else "request",
                    "message": err.get("msg", "Format masukan tidak valid"),
                }
            )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "detail": "Data masukan tidak valid.",
                "code": "VALIDATION_ERROR",
                "errors": formatted_errors,
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        # Tidak pernah membocorkan stack trace internal ke respons klien
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "Terjadi kesalahan internal pada server.",
                "code": "INTERNAL_SERVER_ERROR",
                "errors": [],
            },
        )
