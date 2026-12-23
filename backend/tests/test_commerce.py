import csv
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import create_database_schema, get_engine
from app.core.security import create_access_token
from app.main import app
from app.models import Cart, CartItem, Dish, Order, OrderItem, Restaurant, User
from app.services.commerce import advance_order_status
from app.services.dataset_import import import_dataset, validate_dataset


@pytest.fixture
def commerce_data() -> dict[str, object]:
    engine = get_engine()
    create_database_schema()
    user_id = uuid4()
    other_user_id = uuid4()
    restaurant = Restaurant(
        name=f"Commerce test {user_id}",
        city="Pune",
        cuisine="South Indian",
        rating=Decimal("4.5"),
        is_open=True,
        delivery_fee=Decimal("30.00"),
    )
    other_restaurant = Restaurant(
        name=f"Other test {user_id}",
        city="Mumbai",
        cuisine="Chinese",
        rating=Decimal("3.5"),
        is_open=True,
    )
    with Session(engine) as db:
        db.add_all(
            [
                User(id=user_id, diet="veg", allergens=[], city="Pune", budget=500),
                User(id=other_user_id, diet="veg", allergens=[], city="Pune", budget=500),
                restaurant,
                other_restaurant,
            ]
        )
        db.flush()
        first_dish = Dish(
            restaurant_id=restaurant.id,
            name="Test Masala Dosa",
            category="Main",
            veg_type="veg",
            jain_friendly=True,
            spice_level=0,
            allergens=[],
            price=Decimal("120.00"),
            prep_minutes=12,
            rating=Decimal("4.2"),
            available=True,
        )
        second_dish = Dish(
            restaurant_id=restaurant.id,
            name="Test Lemon Rice",
            category="Main",
            veg_type="veg",
            jain_friendly=False,
            spice_level=2,
            allergens=[],
            price=Decimal("80.00"),
            prep_minutes=20,
            rating=Decimal("4.0"),
            available=True,
        )
        unavailable_dish = Dish(
            restaurant_id=restaurant.id,
            name="Unavailable Dish",
            veg_type="nonveg",
            jain_friendly=False,
            spice_level=1,
            allergens=[],
            price=Decimal("200.00"),
            prep_minutes=15,
            available=False,
        )
        other_dish = Dish(
            restaurant_id=other_restaurant.id,
            name="Other Restaurant Dish",
            veg_type="veg",
            jain_friendly=True,
            spice_level=1,
            allergens=[],
            price=Decimal("50.00"),
            prep_minutes=10,
            available=True,
        )
        db.add_all([first_dish, second_dish, unavailable_dish, other_dish])
        db.commit()
        ids = {
            "user_id": user_id,
            "other_user_id": other_user_id,
            "restaurant_id": restaurant.id,
            "other_restaurant_id": other_restaurant.id,
            "dish_id": first_dish.id,
            "second_dish_id": second_dish.id,
            "unavailable_dish_id": unavailable_dish.id,
            "other_dish_id": other_dish.id,
        }
    ids["token"] = create_access_token(user_id)
    ids["other_token"] = create_access_token(other_user_id)
    ids["engine"] = engine
    yield ids
    with Session(engine) as db:
        for order in db.scalars(
            select(Order).where(Order.user_id.in_([user_id, other_user_id]))
        ).all():
            db.delete(order)
        for cart in db.scalars(
            select(Cart).where(Cart.user_id.in_([user_id, other_user_id]))
        ).all():
            db.delete(cart)
        db.flush()
        for dish in db.scalars(
            select(Dish).where(
                Dish.restaurant_id.in_([restaurant.id, other_restaurant.id])
            )
        ).all():
            db.delete(dish)
        db.delete(restaurant)
        db.delete(other_restaurant)
        db.delete(db.get(User, user_id))
        db.delete(db.get(User, other_user_id))
        db.commit()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _auth(data: dict[str, object], *, other: bool = False) -> dict[str, str]:
    token = data["other_token"] if other else data["token"]
    return {"Authorization": f"Bearer {token}"}


def test_restaurant_search_city_cuisine_vegetarian_rating_and_paging(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    response = client.get(
        "/api/restaurants",
        params={
            "city": "Pune",
            "cuisine": "south indian",
            "vegetarian": "true",
            "minimum_rating": 4,
            "offset": 0,
            "limit": 2,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] >= 1
    assert len(body["items"]) <= 2
    assert all(item["city"] == "Pune" for item in body["items"])
    assert any(item["id"] == str(commerce_data["restaurant_id"]) for item in body["items"])

    elsewhere = client.get("/api/restaurants", params={"city": "Mumbai"})
    assert all(item["city"] == "Mumbai" for item in elsewhere.json()["items"])


def test_restaurant_detail_and_filter_options(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    response = client.get(f"/api/restaurants/{commerce_data['restaurant_id']}")
    assert response.status_code == 200
    assert response.json()["estimated_delivery_minutes"] >= 21
    filtered = client.get(
        "/api/restaurants",
        params={
            "max_delivery_fee": "30",
            "max_delivery_eta": "40",
            "is_open": "true",
            "search": "Commerce test",
        },
    )
    assert filtered.status_code == 200
    assert any(x["id"] == str(commerce_data["restaurant_id"]) for x in filtered.json()["items"])


def test_menu_filters_and_dish_lookup(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    restaurant_id = commerce_data["restaurant_id"]
    menu = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        params={"vegetarian": True, "min_price": 100, "search": "Dosa"},
    )
    assert menu.status_code == 200
    assert [item["name"] for item in menu.json()["items"]] == ["Test Masala Dosa"]
    dish = client.get(f"/api/dishes/{commerce_data['dish_id']}")
    assert dish.status_code == 200
    assert dish.json()["price"] == "120.00"
    assert client.get(f"/api/restaurants/{uuid4()}/menu").status_code == 404


def test_cart_add_update_remove_totals_and_empty(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    headers = _auth(commerce_data)
    empty = client.get("/api/cart", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["total"] == "0.00"

    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["dish_id"]), "quantity": 2},
    )
    assert added.status_code == 200
    assert added.json()["total"] == "240.00"
    item_id = added.json()["items"][0]["id"]

    second = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["second_dish_id"]), "quantity": 1},
    )
    assert second.json()["total"] == "320.00"
    assert len(second.json()["items"]) == 2
    updated = client.patch(
        f"/api/cart/items/{item_id}", headers=headers, json={"quantity": 3}
    )
    assert updated.json()["total"] == "440.00"
    removed = client.delete(f"/api/cart/items/{item_id}", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["total"] == "80.00"
    cleared = client.delete("/api/cart", headers=headers)
    assert cleared.json()["items"] == []
    assert cleared.json()["total"] == "0.00"


def test_cart_rejects_unauthenticated_cross_user_and_mixed_restaurant(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    assert client.get("/api/cart").status_code == 401
    headers = _auth(commerce_data)
    added = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["dish_id"])},
    )
    item_id = added.json()["items"][0]["id"]
    assert client.get("/api/cart", headers=_auth(commerce_data, other=True)).json()["items"] == []
    assert (
        client.patch(
            f"/api/cart/items/{item_id}",
            headers=_auth(commerce_data, other=True),
            json={"quantity": 2},
        ).status_code
        == 404
    )
    mixed = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["other_dish_id"])},
    )
    assert mixed.status_code == 409


def test_cart_rejects_invalid_quantity_unavailable_dish_and_client_price(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    headers = _auth(commerce_data)
    for quantity in (0, -1, 100):
        response = client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": str(commerce_data["dish_id"]), "quantity": quantity},
        )
        assert response.status_code == 422
    tampered = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["dish_id"]), "unit_price": 0},
    )
    assert tampered.status_code == 422
    unavailable = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["unavailable_dish_id"])},
    )
    assert unavailable.status_code == 409
    invalid_id = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": str(uuid4())}
    )
    assert invalid_id.status_code == 404


def test_order_creation_history_tracking_snapshot_and_cancel(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    headers = _auth(commerce_data)
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["dish_id"]), "quantity": 2},
    )
    preview = client.get("/api/orders/preview", headers=headers)
    assert preview.status_code == 200
    assert preview.json()["subtotal"] == "240.00"
    assert preview.json()["delivery_fee"] == "30.00"
    assert preview.json()["total_amount"] == "270.00"
    assert preview.json()["delivery_eta_minutes"] == 21
    confirmation = client.post("/api/orders/preview", headers=headers)
    assert confirmation.status_code == 200
    response = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": confirmation.json()["confirmation_id"]},
    )
    assert response.status_code == 201
    order = response.json()
    assert order["status"] == "PLACED"
    assert order["delivery_fee"] == "30.00"
    assert order["total_amount"] == "270.00"
    assert order["items"][0]["dish_name"] == "Test Masala Dosa"
    assert order["delivery_eta_minutes"] == 21
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    history = client.get("/api/orders", headers=headers)
    assert history.status_code == 200
    assert history.json()["total"] == 1
    assert client.get(f"/api/orders/{order['id']}", headers=headers).json()["status"] == "PLACED"
    assert client.get(
        f"/api/orders/{order['id']}", headers=_auth(commerce_data, other=True)
    ).status_code == 404
    cancelled = client.post(f"/api/orders/{order['id']}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    assert client.post(f"/api/orders/{order['id']}/cancel", headers=headers).status_code == 409


def test_order_requires_secure_confirmation_and_rejects_replay_or_cart_changes(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    headers = _auth(commerce_data)
    assert client.post("/api/orders", headers=headers, json={}).status_code == 422
    assert (
        client.post(
            "/api/orders", headers=headers, json={"confirmation_id": "x" * 40}
        ).status_code
        == 409
    )
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["dish_id"])},
    )
    preview = client.post("/api/orders/preview", headers=headers)
    assert preview.status_code == 200
    confirmation_id = preview.json()["confirmation_id"]
    assert len(confirmation_id) >= 40

    client.patch(
        f"/api/cart/items/{client.get('/api/cart', headers=headers).json()['items'][0]['id']}",
        headers=headers,
        json={"quantity": 2},
    )
    changed = client.post(
        "/api/orders", headers=headers, json={"confirmation_id": confirmation_id}
    )
    assert changed.status_code == 409
    assert client.get("/api/orders", headers=headers).json()["total"] == 0

    fresh_preview = client.post("/api/orders/preview", headers=headers)
    fresh_confirmation_id = fresh_preview.json()["confirmation_id"]
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": fresh_confirmation_id},
    )
    assert placed.status_code == 201
    replay = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": fresh_confirmation_id},
    )
    assert replay.status_code == 409


def test_closed_restaurant_and_unavailable_dish_cannot_be_ordered(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    headers = _auth(commerce_data)
    assert client.post(
        "/api/cart/items", headers=headers, json={"dish_id": str(commerce_data["dish_id"])}
    ).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers)
    confirmation_id = preview.json()["confirmation_id"]
    with Session(commerce_data["engine"]) as db:
        restaurant = db.get(Restaurant, commerce_data["restaurant_id"])
        restaurant.is_open = False
        db.commit()
    closed = client.post(
        "/api/orders", headers=headers, json={"confirmation_id": confirmation_id}
    )
    assert closed.status_code == 409
    assert client.get("/api/orders/preview", headers=headers).status_code == 409

    with Session(commerce_data["engine"]) as db:
        restaurant = db.get(Restaurant, commerce_data["restaurant_id"])
        restaurant.is_open = True
        dish = db.get(Dish, commerce_data["dish_id"])
        dish.available = False
        db.commit()
    unavailable = client.post(
        "/api/orders", headers=headers, json={"confirmation_id": confirmation_id}
    )
    assert unavailable.status_code == 409


def test_order_transaction_rolls_back_and_cart_is_retained(
    client: TestClient, commerce_data: dict[str, object]
) -> None:
    headers = _auth(commerce_data)
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": str(commerce_data["dish_id"])},
    )
    preview = client.post("/api/orders/preview", headers=headers)

    def fail_order_item_flush(session, flush_context, instances) -> None:
        if any(isinstance(value, OrderItem) for value in session.new):
            raise IntegrityError("test failure", {}, RuntimeError("forced failure"))

    event.listen(Session, "before_flush", fail_order_item_flush)
    try:
        response = TestClient(app, raise_server_exceptions=False).post(
            "/api/orders",
            headers=headers,
            json={"confirmation_id": preview.json()["confirmation_id"]},
        )
    finally:
        event.remove(Session, "before_flush", fail_order_item_flush)
    assert response.status_code == 409
    assert len(client.get("/api/cart", headers=headers).json()["items"]) == 1
    assert client.get("/api/orders", headers=headers).json()["total"] == 0


def test_development_order_status_simulator_advances_valid_transitions(
    commerce_data: dict[str, object]
) -> None:
    engine = commerce_data["engine"]
    user_id = commerce_data["user_id"]
    with Session(engine) as db:
        order = Order(
            user_id=user_id,
            restaurant_id=commerce_data["restaurant_id"],
            status="PLACED",
            total_amount=Decimal("0.00"),
        )
        db.add(order)
        db.commit()
        order_id = order.id
        assert advance_order_status(db, order_id).status == "ACCEPTED"
        assert advance_order_status(db, order_id).status == "PREPARING"
        assert advance_order_status(db, order_id).status == "OUT_FOR_DELIVERY"
        assert advance_order_status(db, order_id).status == "DELIVERED"


def _write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target)
        writer.writerow(headers)
        writer.writerows(rows)


def test_dataset_validation_rejects_missing_required_values(tmp_path: Path) -> None:
    _write_csv(
        tmp_path / "restaurants.csv",
        ["id", "name"],
        [["R-invalid", ""]],
    )
    _write_csv(
        tmp_path / "dishes.csv",
        ["id"],
        [],
    )
    with pytest.raises(ValueError, match="missing required columns"):
        validate_dataset(tmp_path)


def test_dataset_import_is_idempotent_and_loads_spice_zero(
    tmp_path: Path, client: TestClient, commerce_data: dict[str, object]
) -> None:
    suffix = uuid4().hex[:8]
    restaurant_external_id = f"TR-{suffix}"
    dish_external_id = f"TD-{suffix}"
    _write_csv(
        tmp_path / "restaurants.csv",
        [
            "id", "name", "city", "cuisine", "description", "lat", "lng", "rating",
            "open_hours", "is_open", "price_band",
        ],
        [[restaurant_external_id, "Import Test", "Pune", "Test", "untrusted description", "",
          "", "4.0", "10:00-22:00", "True", "2"]],
    )
    _write_csv(
        tmp_path / "dishes.csv",
        [
            "id", "restaurant_id", "name", "veg_type", "jain_friendly", "spice_level",
            "allergens", "price", "prep_minutes", "rating",
        ],
        [[dish_external_id, restaurant_external_id, "Imported Dish", "veg", "True", "0",
          "", "55", "12", "4.0"]],
    )
    try:
        with Session(commerce_data["engine"]) as db:
            first = import_dataset(db, tmp_path)
        with Session(commerce_data["engine"]) as db:
            second = import_dataset(db, tmp_path)
        assert (first.restaurants_inserted, first.dishes_inserted) == (1, 1)
        assert (second.restaurants_inserted, second.dishes_inserted) == (0, 0)
        assert (second.restaurants_skipped, second.dishes_skipped) == (1, 1)
        with Session(commerce_data["engine"]) as db:
            dish = db.scalar(select(Dish).where(Dish.external_id == dish_external_id))
            assert dish is not None
            assert dish.spice_level == 0
            assert dish.allergens == []
        assert client.get(f"/api/restaurants/{restaurant_external_id}").status_code == 200
        assert (
            client.get(f"/api/restaurants/{restaurant_external_id}/menu").json()["total"]
            == 1
        )
        added = client.post(
            "/api/cart/items",
            headers=_auth(commerce_data),
            json={"dish_id": dish_external_id, "quantity": 1},
        )
        assert added.status_code == 200
        assert added.json()["items"][0]["dish_name"] == "Imported Dish"
        client.delete("/api/cart", headers=_auth(commerce_data))
    finally:
        with Session(commerce_data["engine"]) as db:
            dish = db.scalar(select(Dish).where(Dish.external_id == dish_external_id))
            restaurant = db.scalar(
                select(Restaurant).where(Restaurant.external_id == restaurant_external_id)
            )
            if dish is not None:
                db.execute(delete(CartItem).where(CartItem.dish_id == dish.id))
                db.delete(dish)
            if restaurant is not None:
                db.delete(restaurant)
            db.commit()
