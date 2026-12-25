import argparse
import csv
import importlib.util
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app import import_production_dataset
from app import import_dataset as local_import_dataset
from app.models import Dish, Restaurant
from app.services import dataset_import


ROOT = Path(__file__).resolve().parents[2]
SMOKE_PATH = ROOT / "scripts" / "smoke.py"
SMOKE_SPEC = importlib.util.spec_from_file_location("twiggy_smoke", SMOKE_PATH)
assert SMOKE_SPEC is not None and SMOKE_SPEC.loader is not None
smoke = importlib.util.module_from_spec(SMOKE_SPEC)
SMOKE_SPEC.loader.exec_module(smoke)

PRODUCTION_URL = (
    "postgresql+psycopg://db.provider.invalid/twiggy_prod?sslmode=verify-full"
)


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://api.example.invalid", "https://api.example.invalid"),
        ("http://localhost:8000", "http://localhost:8000"),
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("http://[::1]:8000", "http://[::1]:8000"),
    ],
)
def test_smoke_base_url_accepts_https_or_recognized_loopback(
    url: str, expected: str
) -> None:
    assert smoke._base_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.invalid",
        "http://192.0.2.10",
        "ftp://localhost",
        "https://",
        "https://[::1",
        "https://api.example.invalid:70000",
    ],
)
def test_smoke_base_url_rejects_remote_http_and_malformed_urls(url: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        smoke._base_url(url)


def test_smoke_allergen_rejection_requires_specific_detail() -> None:
    expected = httpx.Response(
        409,
        json={
            "detail": (
                "Dish seeded soy dish is incompatible with the saved dietary "
                "restrictions."
            )
        },
    )
    unrelated = httpx.Response(
        409,
        json={"detail": "Dish or restaurant is unavailable."},
    )

    assert smoke.is_allergen_conflict_response(expected)
    assert not smoke.is_allergen_conflict_response(unrelated)
    assert not smoke.is_allergen_conflict_response(
        httpx.Response(200, json=expected.json())
    )


@pytest.mark.parametrize(
    "url,host",
    [
        ("postgresql+psycopg://db.other.invalid/twiggy_prod?sslmode=require",
         "db.approved.invalid"),
        ("postgresql+psycopg://DB.APPROVED.INVALID/twiggy_prod?sslmode=require",
         "db.approved.invalid"),
    ],
)
def test_production_database_url_requires_exact_expected_host(
    url: str, host: str
) -> None:
    with pytest.raises(ValueError, match="does not match --expected-host"):
        import_production_dataset._production_database_url(url, host)


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost.localdomain",
        "127.0.0.1",
        "[::1]",
        "host.docker.internal",
        "gateway.docker.internal",
        "postgres",
        "db",
        "dev.localhost",
    ],
)
def test_production_database_url_rejects_local_hosts(host: str) -> None:
    expected_host = host[1:-1] if host.startswith("[") else host
    url = f"postgresql+psycopg://{host}/twiggy_prod?sslmode=require"

    with pytest.raises(ValueError, match="refuses localhost"):
        import_production_dataset._production_database_url(url, expected_host)


def test_production_database_url_rejects_multi_host_values() -> None:
    url = (
        "postgresql+psycopg://db-one.provider.invalid,db-two.provider.invalid/"
        "twiggy_prod?sslmode=require"
    )
    with pytest.raises(ValueError, match="multiple hosts"):
        import_production_dataset._production_database_url(
            url,
            "db-one.provider.invalid",
        )


def test_production_database_url_accepts_an_exact_private_cloud_host() -> None:
    url = "postgresql+psycopg://10.42.0.5/twiggy_prod?sslmode=verify-ca"

    parsed = import_production_dataset._production_database_url(url, "10.42.0.5")

    assert parsed.host == "10.42.0.5"


def test_production_database_url_validation_errors_do_not_echo_credentials() -> None:
    url = (
        "postgresql+psycopg://user:do-not-print@db.provider.invalid/"
        "twiggy_prod?sslmode=disable"
    )

    with pytest.raises(ValueError) as error:
        import_production_dataset._production_database_url(
            url,
            "db.provider.invalid",
        )

    assert "do-not-print" not in str(error.value)
    assert url not in str(error.value)


@pytest.mark.parametrize("sslmode", ["require", "verify-ca", "verify-full"])
def test_production_database_url_accepts_secure_ssl_modes(sslmode: str) -> None:
    url = f"postgresql+psycopg://db.provider.invalid/twiggy_prod?sslmode={sslmode}"

    assert import_production_dataset._production_database_url(
        url,
        "db.provider.invalid",
    ).host == "db.provider.invalid"


def test_production_database_url_rejects_insecure_or_unconfirmed_tls() -> None:
    disabled = (
        "postgresql+psycopg://db.provider.invalid/twiggy_prod?sslmode=disable"
    )
    missing = "postgresql+psycopg://db.provider.invalid/twiggy_prod"

    with pytest.raises(ValueError, match="secure PostgreSQL sslmode"):
        import_production_dataset._production_database_url(
            disabled,
            "db.provider.invalid",
            provider_enforces_tls=True,
        )
    with pytest.raises(ValueError, match="secure sslmode or confirm"):
        import_production_dataset._production_database_url(
            missing,
            "db.provider.invalid",
        )
    assert import_production_dataset._production_database_url(
        missing,
        "db.provider.invalid",
        provider_enforces_tls=True,
    ).host == "db.provider.invalid"


def test_production_import_requires_confirmation_before_preflight(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = import_production_dataset.main(
        ["--expected-host", "db.provider.invalid"]
    )

    assert result == 2
    assert "--confirm-production" in capsys.readouterr().err


def test_production_import_requires_expected_host() -> None:
    with pytest.raises(SystemExit) as error:
        import_production_dataset.main(["--confirm-production"])

    assert error.value.code == 2


def test_production_import_rejects_wrong_counts_before_engine_creation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DATABASE_URL", PRODUCTION_URL)
    monkeypatch.setattr(
        import_production_dataset,
        "validate_dataset",
        lambda _: ([{}] * 119, [{}] * 3000),
    )
    monkeypatch.setattr(
        import_production_dataset,
        "create_engine",
        lambda *args, **kwargs: pytest.fail("database engine must not be made"),
    )
    result = import_production_dataset.main(
        [
            "--confirm-production",
            "--expected-host",
            "db.provider.invalid",
            "--dataset-dir",
            str(tmp_path),
        ]
    )

    assert result == 2


def _write_catalog(dataset_dir: Path, *, restaurant_count: int, dish_count: int) -> None:
    restaurant_fields = [
        "id", "name", "city", "cuisine", "description", "lat", "lng", "rating",
        "open_hours", "is_open", "price_band",
    ]
    dish_fields = [
        "id", "restaurant_id", "name", "veg_type", "jain_friendly", "spice_level",
        "allergens", "price", "prep_minutes", "rating",
    ]
    with (dataset_dir / "restaurants.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=restaurant_fields)
        writer.writeheader()
        for index in range(restaurant_count):
            writer.writerow(
                {
                    "id": f"R{index:03d}",
                    "name": f"Restaurant {index}",
                    "city": "Pune",
                    "cuisine": "Test",
                    "description": "",
                    "lat": "",
                    "lng": "",
                    "rating": "4.5",
                    "open_hours": "",
                    "is_open": "true",
                    "price_band": "1",
                }
            )
    with (dataset_dir / "dishes.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=dish_fields)
        writer.writeheader()
        for index in range(dish_count):
            writer.writerow(
                {
                    "id": f"D{index:04d}",
                    "restaurant_id": f"R{index % restaurant_count:03d}",
                    "name": f"Dish {index}",
                    "veg_type": "veg",
                    "jain_friendly": "true",
                    "spice_level": "1",
                    "allergens": "soy",
                    "price": "10.00",
                    "prep_minutes": "10",
                    "rating": "",
                }
            )


class _Scalars:
    def __init__(self, values):
        self.values = values

    def all(self):
        return list(self.values)


class _MemorySession:
    def __init__(self):
        self.restaurants = []
        self.dishes = []
        self.query_number = 0
        self.transaction_count = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def begin(self):
        self.transaction_count += 1
        return nullcontext()

    def scalars(self, statement):
        self.query_number += 1
        if self.query_number == 1 or self.query_number == 3:
            return _Scalars([])
        if self.query_number == 2:
            return _Scalars(self.restaurants)
        raise AssertionError("Unexpected dataset import query.")

    def add_all(self, rows):
        for row in rows:
            if isinstance(row, Restaurant):
                row.id = uuid4()
                self.restaurants.append(row)
            elif isinstance(row, Dish):
                self.dishes.append(row)
            else:
                raise AssertionError("Unexpected model type.")

    def flush(self):
        pass


def test_production_import_uses_preflight_snapshot_if_csv_changes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _write_catalog(tmp_path, restaurant_count=120, dish_count=3000)
    monkeypatch.setenv("DATABASE_URL", PRODUCTION_URL)
    memory_session = _MemorySession()
    engine = type("FakeEngine", (), {"dispose": lambda self: None})()
    monkeypatch.setattr(
        import_production_dataset,
        "create_engine",
        lambda *args, **kwargs: engine,
    )

    def mutate_dataset(engine, *, apply_compatibility_updates):
        assert apply_compatibility_updates is False
        _write_catalog(tmp_path, restaurant_count=1, dish_count=1)

    monkeypatch.setattr(
        import_production_dataset,
        "create_database_schema",
        mutate_dataset,
    )
    monkeypatch.setattr(import_production_dataset, "_verify_metadata_schema", lambda _: None)
    monkeypatch.setattr(
        import_production_dataset,
        "Session",
        lambda _: memory_session,
    )

    original_validator = dataset_import.validate_dataset
    monkeypatch.setattr(
        dataset_import,
        "validate_dataset",
        lambda _: pytest.fail("the changed CSV must not be reread"),
    )
    try:
        result = import_production_dataset.main(
            [
                "--confirm-production",
                "--expected-host",
                "db.provider.invalid",
                "--dataset-dir",
                str(tmp_path),
            ]
        )
    finally:
        monkeypatch.setattr(dataset_import, "validate_dataset", original_validator)

    assert result == 0
    assert len(memory_session.restaurants) == 120
    assert len(memory_session.dishes) == 3000
    assert memory_session.transaction_count == 1
    assert memory_session.restaurants[0].external_id == "R000"
    assert memory_session.dishes[0].external_id == "D0000"


def test_local_import_cli_passes_its_validated_dataset_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    validated_data = ([{"external_id": "R-original"}], [{"external_id": "D-original"}])
    imported = {}
    engine = SimpleNamespace(disposed=False)
    engine.dispose = lambda: setattr(engine, "disposed", True)
    db = SimpleNamespace()
    stats = SimpleNamespace(
        restaurants_inserted=0,
        restaurants_skipped=1,
        dishes_inserted=0,
        dishes_skipped=1,
    )

    monkeypatch.setattr(sys, "argv", ["import_dataset", str(tmp_path)])
    monkeypatch.setattr(local_import_dataset, "create_test_engine", lambda: engine)
    monkeypatch.setattr(
        local_import_dataset,
        "validate_dataset",
        lambda _: validated_data,
    )
    monkeypatch.setattr(
        local_import_dataset,
        "sessionmaker",
        lambda **kwargs: lambda: _FakeSessionContext(db),
    )

    def capture_import(session, dataset_dir, *, validated_data):
        imported["data"] = validated_data
        return stats

    monkeypatch.setattr(local_import_dataset, "import_dataset", capture_import)

    local_import_dataset.main()

    assert imported["data"][0] is validated_data[0]
    assert imported["data"][1] is validated_data[1]
    assert engine.disposed


class _FakeSessionContext:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self.value

    def __exit__(self, *_):
        return False
