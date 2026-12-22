import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError

from app.core.database import DatabaseConfigurationError


logger = logging.getLogger(__name__)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DatabaseConfigurationError)
    async def database_configuration_error(
        request: Request, exc: DatabaseConfigurationError
    ) -> JSONResponse:
        logger.error("Database configuration error on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=503,
            content={"detail": "Database configuration is invalid."},
        )

    @app.exception_handler(OperationalError)
    async def database_unavailable(
        request: Request, exc: OperationalError
    ) -> JSONResponse:
        logger.error(
            "Database connection failed on %s: %s",
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=503,
            content={"detail": "Database is temporarily unavailable."},
        )

    @app.exception_handler(IntegrityError)
    async def database_integrity_error(
        request: Request, exc: IntegrityError
    ) -> JSONResponse:
        logger.warning(
            "Database constraint rejected a request on %s: %s",
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=409,
            content={"detail": "The request conflicts with existing data."},
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(
        request: Request, exc: SQLAlchemyError
    ) -> JSONResponse:
        logger.error(
            "Database operation failed on %s: %s",
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "A database error occurred."},
        )
