import ipaddress
import os

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url


def validate_test_database_url(value: str | None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("TEST_DATABASE_URL must be explicitly set.")

    candidate = value.strip()
    try:
        url = make_url(candidate)
    except Exception:
        raise ValueError("TEST_DATABASE_URL must be a valid PostgreSQL URL.") from None

    if not url.drivername.startswith("postgresql"):
        raise ValueError("TEST_DATABASE_URL must use PostgreSQL.")

    try:
        port = url.port
    except ValueError:
        raise ValueError("TEST_DATABASE_URL must be a valid PostgreSQL URL.") from None
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("TEST_DATABASE_URL must be a valid PostgreSQL URL.")

    host = url.host or ""
    is_localhost = host.rstrip(".").casefold() == "localhost"
    if not is_localhost:
        try:
            is_localhost = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_localhost = False
    if not is_localhost:
        raise ValueError(
            "TEST_DATABASE_URL host must be localhost or a loopback address."
        )
    if any(
        key.casefold() in {"host", "hostaddr", "service", "servicefile"}
        for key in url.query
    ):
        raise ValueError(
            "TEST_DATABASE_URL cannot override its local host through query options."
        )

    if not url.database or "test" not in url.database.casefold():
        raise ValueError(
            "TEST_DATABASE_URL database name must contain 'test'."
        )

    return candidate


def require_test_database_url() -> str:
    return validate_test_database_url(os.environ.get("TEST_DATABASE_URL"))


def create_test_engine() -> Engine:
    return create_engine(require_test_database_url(), pool_pre_ping=True)
