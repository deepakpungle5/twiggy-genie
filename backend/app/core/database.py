from collections.abc import Generator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.models.base import Base


class DatabaseConfigurationError(Exception):
    pass


@lru_cache
def get_engine() -> Engine:
    try:
        database_url: URL = make_url(settings.database_url)
    except (ArgumentError, ValueError):
        raise DatabaseConfigurationError(
            "DATABASE_URL is invalid. URL-encode reserved characters in credentials."
        ) from None

    if not database_url.drivername.startswith("postgresql"):
        raise DatabaseConfigurationError("DATABASE_URL must use PostgreSQL.")

    return create_engine(database_url, pool_pre_ping=True)


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    with get_session_factory()() as session:
        yield session


def get_db() -> Generator[Session, None, None]:
    with session_scope() as session:
        yield session


def create_database_schema() -> None:
    Base.metadata.create_all(bind=get_engine())
