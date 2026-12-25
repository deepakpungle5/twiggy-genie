import os
from collections.abc import Callable, Iterator
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import create_database_schema, get_engine
from app.core.rate_limit import _subject_hash
from app.core.testing_database import create_test_engine, require_test_database_url
from app.main import app
from app.models import CartItem, Dish, Order, OrderItem, RateLimitBucket, Restaurant
from app.services.dataset_import import DEFAULT_DATASET_DIR, import_dataset
from dataset_setup import require_dataset_files, resolve_dataset_dir


DATABASE_FREE_TEST_MODULES = {
    "test_deployment_safety_unit.py",
    "test_test_database_guard.py",
    "test_rate_limit_unit.py",
}


def _running_guard_unit_tests(config: pytest.Config) -> bool:
    args = [arg.split("::", 1)[0] for arg in config.args if arg]
    return bool(args) and all(Path(arg).name in DATABASE_FREE_TEST_MODULES for arg in args)


def pytest_configure(config: pytest.Config) -> None:
    if _running_guard_unit_tests(config):
        return
    try:
        test_database_url = require_test_database_url()
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from None

    settings.database_url = test_database_url


@pytest.fixture(scope="session", autouse=True)
def seed_test_database(request: pytest.FixtureRequest) -> None:
    if _running_guard_unit_tests(request.config):
        return

    dataset_dir = resolve_dataset_dir(
        os.environ.get("DATASET_DIR"),
        DEFAULT_DATASET_DIR,
    )
    require_dataset_files(dataset_dir)

    engine = create_test_engine()
    try:
        create_database_schema(engine)
        with Session(engine) as db:
            import_dataset(db, dataset_dir)
    finally:
        engine.dispose()


@pytest.fixture
def rate_limit_test_host_factory(
    request: pytest.FixtureRequest,
) -> Iterator[Callable[[str], str]]:
    hosts: set[str] = set()
    worker_id = getattr(request.config, "workerinput", {}).get(
        "workerid", "master"
    )

    def make_host(label: str) -> str:
        identity = f"{worker_id}:{request.node.nodeid}:{label}"
        host = f"test-{sha256(identity.encode()).hexdigest()[:24]}"
        hosts.add(host)
        return host

    yield make_host

    if hosts:
        subject_hashes = {
            _subject_hash("client_ip", host.strip().lower()) for host in hosts
        }
        with Session(get_engine()) as db:
            db.execute(
                delete(RateLimitBucket).where(
                    RateLimitBucket.scope.in_(
                        {"signup_ip", "login_ip", "evaluation_ip"}
                    ),
                    RateLimitBucket.subject_hash.in_(subject_hashes),
                )
            )
            db.commit()


DietaryCatalogCleanup = Callable[
    [Engine, dict[str, UUID], dict[str, UUID]], None
]


@pytest.fixture
def dietary_catalog_cleanup() -> DietaryCatalogCleanup:
    def cleanup(
        engine: Engine,
        dish_ids: dict[str, UUID],
        restaurant_ids: dict[str, UUID],
    ) -> None:
        fixture_dish_ids = tuple(dish_ids.values())
        fixture_restaurant_ids = tuple(restaurant_ids.values())
        with Session(engine) as db:
            seeded_counts = (
                db.scalar(
                    select(func.count())
                    .select_from(Restaurant)
                    .where(Restaurant.external_id.is_not(None))
                )
                or 0,
                db.scalar(
                    select(func.count())
                    .select_from(Dish)
                    .where(Dish.external_id.is_not(None))
                )
                or 0,
            )
            assert seeded_counts == (120, 3000)

            order_ids = set(
                db.scalars(
                    select(Order.id).where(
                        Order.restaurant_id.in_(fixture_restaurant_ids)
                    )
                ).all()
            )
            order_ids.update(
                db.scalars(
                    select(Order.id)
                    .join(OrderItem, OrderItem.order_id == Order.id)
                    .where(OrderItem.dish_id.in_(fixture_dish_ids))
                ).all()
            )
            for order_id in order_ids:
                order = db.get(Order, order_id)
                if order is not None:
                    db.delete(order)
            db.flush()

            db.execute(
                delete(CartItem).where(CartItem.dish_id.in_(fixture_dish_ids))
            )
            db.flush()

            for dish_id in fixture_dish_ids:
                dish = db.get(Dish, dish_id)
                if dish is not None:
                    db.delete(dish)
            for restaurant_id in fixture_restaurant_ids:
                restaurant = db.get(Restaurant, restaurant_id)
                if restaurant is not None:
                    db.delete(restaurant)
            db.commit()

            assert not db.scalar(
                select(Dish.id).where(Dish.id.in_(fixture_dish_ids)).limit(1)
            )
            assert not db.scalar(
                select(Restaurant.id)
                .where(Restaurant.id.in_(fixture_restaurant_ids))
                .limit(1)
            )
            assert not db.scalar(
                select(CartItem.id)
                .where(CartItem.dish_id.in_(fixture_dish_ids))
                .limit(1)
            )
            assert not db.scalar(
                select(OrderItem.id)
                .where(OrderItem.dish_id.in_(fixture_dish_ids))
                .limit(1)
            )
            if order_ids:
                assert not db.scalar(
                    select(Order.id).where(Order.id.in_(order_ids)).limit(1)
                )
            remaining_seeded_counts = (
                db.scalar(
                    select(func.count())
                    .select_from(Restaurant)
                    .where(Restaurant.external_id.is_not(None))
                )
                or 0,
                db.scalar(
                    select(func.count())
                    .select_from(Dish)
                    .where(Dish.external_id.is_not(None))
                )
                or 0,
            )
            assert remaining_seeded_counts == seeded_counts

    return cleanup


@pytest.fixture
def dietary_catalog(
    dietary_catalog_cleanup: DietaryCatalogCleanup,
) -> Iterator[dict[str, object]]:
    engine = get_engine()
    prefix = f"Review diet {uuid4()}"
    definitions = {
        "jain_veg": ("veg", True),
        "veg": ("veg", False),
        "egg": ("egg", False),
        "nonveg": ("nonveg", False),
    }
    restaurants: dict[str, Restaurant] = {}
    dishes: dict[str, Dish] = {}
    with Session(engine) as db:
        for key, (veg_type, jain_friendly) in definitions.items():
            restaurant = Restaurant(
                name=f"{prefix} {key}",
                city="Pune",
                cuisine="Review",
                rating=Decimal("4.5"),
                is_open=True,
                latitude=Decimal("18.520400"),
                longitude=Decimal("73.856700"),
                delivery_fee=Decimal("0.00"),
            )
            db.add(restaurant)
            db.flush()
            dish = Dish(
                restaurant_id=restaurant.id,
                name=f"{key} review dish",
                veg_type=veg_type,
                jain_friendly=jain_friendly,
                spice_level=1,
                allergens=[],
                price=Decimal("100.00"),
                prep_minutes=10,
                available=True,
            )
            db.add(dish)
            db.flush()
            restaurants[key] = restaurant
            dishes[key] = dish
        restaurant_ids = {key: row.id for key, row in restaurants.items()}
        dish_ids = {key: row.id for key, row in dishes.items()}
        db.commit()
        data = {
            "prefix": prefix,
            "restaurants": restaurant_ids,
            "dishes": dish_ids,
        }
    yield data
    dietary_catalog_cleanup(engine, dish_ids, restaurant_ids)


@pytest.fixture
def pagination_catalog() -> Iterator[dict[str, object]]:
    engine = get_engine()
    name = f"Review duplicate restaurant {uuid4()}"
    definitions = [
        ("available-1", "veg", True, True),
        ("available-2", "veg", True, True),
        ("available-3", "veg", True, True),
        ("unavailable", "veg", True, False),
        ("nonveg", "nonveg", False, True),
    ]
    restaurants: list[Restaurant] = []
    with Session(engine) as db:
        for key, veg_type, jain_friendly, available in definitions:
            restaurant = Restaurant(
                name=name,
                city="Pune",
                cuisine="Review",
                rating=Decimal("4.5"),
                is_open=True,
                latitude=Decimal("18.520400"),
                longitude=Decimal("73.856700"),
                delivery_fee=Decimal("0.00"),
            )
            db.add(restaurant)
            db.flush()
            db.add(
                Dish(
                    restaurant_id=restaurant.id,
                    name=f"{key} pagination dish",
                    veg_type=veg_type,
                    jain_friendly=jain_friendly,
                    spice_level=1,
                    allergens=[],
                    price=Decimal("100.00"),
                    prep_minutes=10,
                    available=available,
                )
            )
            restaurants.append(restaurant)
        restaurant_ids = [restaurant.id for restaurant in restaurants]
        db.commit()
        data = {
            "name": name,
            "matched_ids": sorted(
                str(restaurant_id) for restaurant_id in restaurant_ids[:3]
            ),
        }
    yield data
    with Session(engine) as db:
        for restaurant_id in restaurant_ids:
            for dish in db.scalars(
                select(Dish).where(Dish.restaurant_id == restaurant_id)
            ).all():
                db.delete(dish)
            db.delete(db.get(Restaurant, restaurant_id))
        db.commit()
