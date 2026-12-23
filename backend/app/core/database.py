from collections.abc import Generator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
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
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE restaurants ADD COLUMN IF NOT EXISTS "
                "delivery_fee NUMERIC(10, 2) NOT NULL DEFAULT 30.00"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE restaurants DROP CONSTRAINT IF EXISTS "
                "ck_restaurants_delivery_fee_nonnegative"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE restaurants ADD CONSTRAINT "
                "ck_restaurants_delivery_fee_nonnegative CHECK (delivery_fee >= 0)"
            )
        )
        connection.execute(
            text("ALTER TABLE dishes ADD COLUMN IF NOT EXISTS category VARCHAR(80)")
        )
        connection.execute(
            text(
                "ALTER TABLE dishes ADD COLUMN IF NOT EXISTS "
                "available BOOLEAN NOT NULL DEFAULT TRUE"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS "
                "dish_name VARCHAR(200) NOT NULL DEFAULT ''"
            )
        )
        connection.execute(
            text("ALTER TABLE carts ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1")
        )
        connection.execute(
            text(
                "ALTER TABLE orders ADD COLUMN IF NOT EXISTS "
                "delivery_fee NUMERIC(10, 2) NOT NULL DEFAULT 0.00"
            )
        )
        connection.execute(
            text("ALTER TABLE orders DROP CONSTRAINT IF EXISTS ck_orders_delivery_fee_nonnegative")
        )
        connection.execute(
            text(
                "ALTER TABLE orders ADD CONSTRAINT ck_orders_delivery_fee_nonnegative "
                "CHECK (delivery_fee >= 0)"
            )
        )
        connection.execute(
            text("ALTER TABLE dishes DROP CONSTRAINT IF EXISTS ck_dishes_spice_level_range")
        )
        connection.execute(
            text(
                "ALTER TABLE dishes ADD CONSTRAINT ck_dishes_spice_level_range "
                "CHECK (spice_level BETWEEN 0 AND 5)"
            )
        )
        connection.execute(
            text(
                "UPDATE orders SET status = CASE status "
                "WHEN 'pending' THEN 'PLACED' WHEN 'confirmed' THEN 'ACCEPTED' "
                "WHEN 'preparing' THEN 'PREPARING' "
                "WHEN 'out_for_delivery' THEN 'OUT_FOR_DELIVERY' "
                "WHEN 'delivered' THEN 'DELIVERED' WHEN 'cancelled' THEN 'CANCELLED' "
                "ELSE status END"
            )
        )
        connection.execute(text("ALTER TABLE orders DROP CONSTRAINT IF EXISTS ck_orders_status"))
        connection.execute(
            text(
                "ALTER TABLE orders ADD CONSTRAINT ck_orders_status CHECK "
                "(status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', "
                "'DELIVERED', 'CANCELLED'))"
            )
        )
