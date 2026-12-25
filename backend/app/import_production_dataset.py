import argparse
import ipaddress
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import create_database_schema
from app.models import Base
from app.services.dataset_import import (
    DEFAULT_DATASET_DIR,
    import_dataset,
    validate_dataset,
)


EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000
LOCAL_DATABASE_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "host.docker.internal",
    "gateway.docker.internal",
    "docker.for.mac.host.internal",
    "postgres",
    "db",
    "database",
}
SECURE_SSL_MODES = {"require", "verify-ca", "verify-full"}


def _production_database_url(
    value: str | None,
    expected_host: str | None,
    *,
    provider_enforces_tls: bool = False,
) -> URL:
    if not value or not value.strip():
        raise ValueError("Set DATABASE_URL explicitly in the current process.")
    if (
        not expected_host
        or expected_host != expected_host.strip()
        or "," in expected_host
    ):
        raise ValueError("An exact --expected-host value is required.")
    try:
        url = make_url(value.strip())
    except (ArgumentError, ValueError):
        raise ValueError("DATABASE_URL must be a valid PostgreSQL URL.") from None

    if not url.drivername.startswith("postgresql"):
        raise ValueError("DATABASE_URL must use PostgreSQL.")
    if not url.host or not url.database:
        raise ValueError("DATABASE_URL must include a remote host and database name.")
    try:
        port = url.port
    except ValueError:
        raise ValueError("DATABASE_URL must use a valid PostgreSQL port.") from None
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("DATABASE_URL must use a valid PostgreSQL port.")

    host = url.host.rstrip(".").casefold()
    if "," in host:
        raise ValueError("DATABASE_URL cannot specify multiple hosts.")
    is_local = host in LOCAL_DATABASE_HOSTS or host.endswith(".localhost")
    if not is_local:
        try:
            address = ipaddress.ip_address(host)
            is_local = address.is_loopback or address.is_unspecified
            ipv4_mapped = getattr(address, "ipv4_mapped", None)
            if ipv4_mapped is not None:
                is_local = is_local or ipv4_mapped.is_loopback
        except ValueError:
            pass
    if is_local or "test" in url.database.casefold():
        raise ValueError(
            "The production import refuses localhost and test-named databases."
        )
    if url.host != expected_host:
        raise ValueError("DATABASE_URL host does not match --expected-host.")
    if any(
        key.casefold() in {"host", "hostaddr", "service", "servicefile"}
        for key in url.query
    ):
        raise ValueError("DATABASE_URL cannot override its target through query options.")
    sslmode_values = [
        value for key, value in url.query.items() if key.casefold() == "sslmode"
    ]
    if len(sslmode_values) > 1 or (
        sslmode_values and isinstance(sslmode_values[0], tuple)
    ):
        raise ValueError("DATABASE_URL must specify at most one sslmode.")
    sslmode = sslmode_values[0] if sslmode_values else None
    if sslmode is None:
        if not provider_enforces_tls:
            raise ValueError(
                "Set a secure sslmode or confirm provider-enforced TLS."
            )
    elif not isinstance(sslmode, str) or sslmode.casefold() not in SECURE_SSL_MODES:
        raise ValueError("DATABASE_URL must use a secure PostgreSQL sslmode.")
    return url


def _verify_metadata_schema(engine) -> None:
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    missing_tables = sorted(set(Base.metadata.tables) - existing_tables)
    missing_columns = []
    for table_name, table in Base.metadata.tables.items():
        if table_name not in existing_tables:
            continue
        existing_columns = {
            column["name"] for column in inspector.get_columns(table_name)
        }
        missing_columns.extend(
            f"{table_name}.{column.name}"
            for column in table.columns
            if column.name not in existing_columns
        )
    if missing_tables or missing_columns:
        raise RuntimeError(
            "Schema is incomplete; missing tables or columns: "
            + ", ".join([*missing_tables, *missing_columns])
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Additively provision the current schema and import the official "
            "dataset into an explicitly selected cloud PostgreSQL database."
        )
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=DEFAULT_DATASET_DIR,
        help="Directory containing the official restaurants.csv and dishes.csv.",
    )
    parser.add_argument(
        "--confirm-production",
        action="store_true",
        help="Explicitly confirm this command may write to the configured cloud database.",
    )
    parser.add_argument(
        "--expected-host",
        required=True,
        help=(
            "Exact database hostname approved by the operator. This confirms the "
            "intended target but does not prove database ownership."
        ),
    )
    parser.add_argument(
        "--provider-enforces-tls",
        action="store_true",
        help=(
            "Confirm TLS is enforced by the cloud provider outside DATABASE_URL; "
            "do not use when sslmode is explicitly insecure."
        ),
    )
    args = parser.parse_args(argv)

    if not args.confirm_production:
        print("Refusing production import without --confirm-production.", file=sys.stderr)
        return 2
    try:
        database_url = _production_database_url(
            os.environ.get("DATABASE_URL"),
            args.expected_host,
            provider_enforces_tls=args.provider_enforces_tls,
        )
        validated_data = validate_dataset(args.dataset_dir)
        restaurants, dishes = validated_data
        if (
            len(restaurants) != EXPECTED_RESTAURANTS
            or len(dishes) != EXPECTED_DISHES
        ):
            raise ValueError(
                "The production importer requires the validated official "
                f"dataset ({EXPECTED_RESTAURANTS} restaurants and "
                f"{EXPECTED_DISHES} dishes)."
            )
    except ValueError as exc:
        print(f"Production import preflight failed: {exc}", file=sys.stderr)
        return 2

    engine = create_engine(database_url, pool_pre_ping=True)
    try:
        create_database_schema(engine, apply_compatibility_updates=False)
        _verify_metadata_schema(engine)
        with Session(engine) as db:
            stats = import_dataset(
                db,
                args.dataset_dir,
                validated_data=validated_data,
            )
    except SQLAlchemyError as exc:
        print(
            "Production import failed during a database operation "
            f"({type(exc).__name__}); details withheld.",
            file=sys.stderr,
        )
        return 2
    except RuntimeError as exc:
        print(f"Production import preflight failed: {exc}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()

    print(
        f"Imported dataset: {stats.restaurants_inserted} restaurants added, "
        f"{stats.restaurants_skipped} existing restaurants left unchanged, "
        f"{stats.dishes_inserted} dishes added, "
        f"{stats.dishes_skipped} existing dishes left unchanged."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
