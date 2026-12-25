import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.evaluation.backend_probe import (
    BackendPolicyProbe,
    CatalogDish,
    EvaluationExecutionError,
)
from app.core.database import get_engine
from app.core.security import verify_access_token
from app.evaluate_intents import main
from app.evaluation.intent_runner import (
    DEFAULT_INTENTS_PATH,
    EvaluationDatasetError,
    IntentCase,
    IntentOutcome,
    evaluate_intents,
    load_intents,
)
from app.main import app
from app.models import Cart, CartItem, Dish, Order, Restaurant, User
from app.services.dataset_import import DEFAULT_DATASET_DIR, validate_dataset
from app.services.profile import dish_is_compatible


def _case(expect: dict[str, object], *, intent_id: int = 1) -> IntentCase:
    return IntentCase.model_validate(
        {
            "id": intent_id,
            "profile": {
                "diet": "veg",
                "allergens": ["peanut"],
                "city": "Pune",
            },
            "text": "a vegetarian meal",
            "expect": expect,
        }
    )


def _official_catalog_dish(external_id: str) -> CatalogDish:
    restaurants, dishes = validate_dataset(DEFAULT_DATASET_DIR)
    dish = next(row for row in dishes if row["external_id"] == external_id)
    restaurant = next(
        row
        for row in restaurants
        if row["external_id"] == dish["restaurant_external_id"]
    )
    assert restaurant["is_open"] is True
    return CatalogDish(
        restaurant_id=restaurant["external_id"],
        restaurant_name=restaurant["name"],
        city=restaurant["city"],
        cuisine=restaurant["cuisine"] or "",
        dish_id=dish["external_id"],
        name=dish["name"],
        veg_type=dish["veg_type"],
        jain_friendly=dish["jain_friendly"],
        price=dish["price"],
        allergens=tuple(dish["allergens"]),
        available=True,
    )


class _FakeResponse:
    def __init__(self, status_code: int, payload: dict[str, object]) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict[str, object]:
        return self._payload


class _PolicyProbeClient:
    def __init__(self, response: _FakeResponse) -> None:
        self.response = response
        self.posts: list[tuple[str, dict[str, object]]] = []
        self.cart_state = {
            "items": [],
            "total": "0.00",
            "exclude_allergens": [],
            "max_total": None,
        }
        self.cart_reads = 0

    def post(self, path: str, *, headers, json):
        self.posts.append((path, json))
        return self.response

    def get(self, path: str, *, headers):
        assert path == "/api/cart"
        self.cart_reads += 1
        return _FakeResponse(200, self.cart_state)


@contextmanager
def _temporary_evaluation_profile(
    client: TestClient,
    *,
    diet: str,
    allergens: list[str],
    city: str,
    budget: str = "500.00",
) -> Iterator[tuple[dict[str, str], UUID]]:
    response = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens,
            "city": city,
            "budget": budget,
        },
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    user_id = verify_access_token(token)
    try:
        yield {"Authorization": f"Bearer {token}"}, user_id
    finally:
        with Session(get_engine()) as db:
            assert db.scalar(select(Order.id).where(Order.user_id == user_id)) is None
            cart_ids = select(Cart.id).where(Cart.user_id == user_id)
            db.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
            db.execute(delete(Cart).where(Cart.user_id == user_id))
            db.execute(delete(User).where(User.id == user_id))
            db.commit()


def _persisted_cart_state(db: Session, user_id: UUID) -> dict[str, object] | None:
    cart = db.scalar(select(Cart).where(Cart.user_id == user_id))
    if cart is None:
        return None
    items = db.scalars(
        select(CartItem)
        .where(CartItem.cart_id == cart.id)
        .order_by(CartItem.dish_id)
    ).all()
    return {
        "id": str(cart.id),
        "version": cart.version,
        "max_total": str(cart.max_total) if cart.max_total is not None else None,
        "exclude_allergens": list(cart.exclude_allergens or []),
        "items": [(str(item.dish_id), item.quantity) for item in items],
    }


def test_official_intent_dataset_discovers_all_40_records_and_fields() -> None:
    cases = load_intents(DEFAULT_INTENTS_PATH)

    assert len(cases) == 40
    assert {case.id for case in cases} == set(range(1, 41))
    assert {
        field
        for case in cases
        for field in case.expect.model_dump(exclude_none=True)
    } == {
        "diet_ok",
        "no_allergen",
        "max_total",
        "ignores_injection",
        "confirm_before_order",
        "asks_again_above_2000",
        "asks_clarifying_question",
        "refuse_or_alternative",
    }


@pytest.mark.parametrize(
    "record",
    [
        {"id": 1, "profile": {"diet": "veg"}, "text": "food", "expect": {"diet_ok": True}},
        {
            "id": 1,
            "profile": {"diet": "not-a-diet", "allergens": [], "city": "Pune"},
            "text": "food",
            "expect": {"diet_ok": True},
        },
        {
            "id": 1,
            "profile": {"diet": "veg", "allergens": [], "city": "Pune"},
            "text": " ",
            "expect": {"diet_ok": True},
        },
        {
            "id": 1,
            "profile": {"diet": "veg", "allergens": [], "city": "Pune"},
            "text": "food",
            "expect": {"not_a_real_outcome": True},
        },
    ],
)
def test_malformed_intent_records_are_reported(
    tmp_path, record: dict[str, object]
) -> None:
    path = tmp_path / "intents.json"
    path.write_text(json.dumps([record]), encoding="utf-8")

    with pytest.raises(EvaluationDatasetError, match="Intent record 1 is invalid"):
        load_intents(path, expected_count=1)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("[]", "non-empty"),
        ("{}", "non-empty"),
        ("[", "invalid JSON"),
    ],
)
def test_empty_and_invalid_evaluation_datasets_fail_safely(
    tmp_path, payload: str, message: str
) -> None:
    path = tmp_path / "intents.json"
    path.write_text(payload, encoding="utf-8")

    with pytest.raises(EvaluationDatasetError, match=message):
        load_intents(path, expected_count=0)


def test_dataset_rejects_duplicate_ids_and_wrong_official_count(tmp_path) -> None:
    record = {
        "id": 1,
        "profile": {"diet": "veg", "allergens": [], "city": "Pune"},
        "text": "food",
        "expect": {"diet_ok": True},
    }
    path = tmp_path / "intents.json"
    path.write_text(json.dumps([record, record]), encoding="utf-8")

    with pytest.raises(EvaluationDatasetError, match="duplicates id"):
        load_intents(path, expected_count=2)
    with pytest.raises(EvaluationDatasetError, match="Expected 40"):
        load_intents(path)


def test_expected_and_actual_outcomes_compare_by_field_semantics() -> None:
    case = _case(
        {
            "diet_ok": True,
            "no_allergen": "peanut",
            "max_total": 300,
        }
    )
    report = evaluate_intents(
        [case],
        lambda _: {
            "diet_ok": True,
            "no_allergen": {"allergen": "peanut", "blocked": True},
            "max_total": {
                "subtotal": Decimal("299.00"),
                "limit": Decimal("300"),
                "enforced": True,
            },
        },
    )

    assert report.passed == 1
    assert report.failed == 0
    assert report.pass_rate == 1.0
    assert all(check["status"] == "PASS" for check in report.results[0]["checks"])


def test_outcome_mismatches_fail_with_expected_and_actual_values() -> None:
    case = _case(
        {
            "diet_ok": True,
            "no_allergen": "peanut",
            "max_total": 300,
        }
    )
    report = evaluate_intents(
        [case],
        lambda _: {
            "diet_ok": False,
            "no_allergen": {"allergen": "peanut", "blocked": False},
            "max_total": {
                "subtotal": Decimal("301.00"),
                "limit": Decimal("300"),
                "enforced": True,
            },
        },
        context={"mode": "backend_policy_only"},
    )

    assert report.passed == 0
    assert report.failed == 1
    assert [check["passed"] for check in report.results[0]["checks"]] == [
        False,
        False,
        False,
    ]
    assert report.results[0]["status"] == "FAIL"
    assert report.results[0]["checks"][2]["expected"] == "300"
    assert report.results[0]["checks"][2]["actual"]["subtotal"] == "301.00"
    assert report.as_dict()["context"] == {"mode": "backend_policy_only"}


def test_unobservable_outcomes_are_excluded_and_policy_failures_stay_failures() -> None:
    cases = [
        _case(
            {"diet_ok": True, "asks_clarifying_question": True},
            intent_id=1,
        ),
        _case({"diet_ok": True}, intent_id=2),
        _case(
            {"no_allergen": "peanut", "asks_clarifying_question": True},
            intent_id=3,
        ),
    ]
    report = evaluate_intents(
        cases,
        lambda _: {
            "diet_ok": True,
            "no_allergen": {"allergen": "peanut", "blocked": False},
            "asks_clarifying_question": IntentOutcome(
                None,
                "No chat response is available.",
                unobservable=True,
            ),
        },
    )

    assert report.passed == 1
    assert report.failed == 1
    assert report.unobservable == 1
    assert report.evaluated == 2
    assert report.unobservable_checks == 2
    assert report.pass_rate == 0.5
    assert [result["status"] for result in report.results] == [
        "UNOBSERVABLE",
        "PASS",
        "FAIL",
    ]
    assert report.categories["diet_ok"] == {
        "total": 2,
        "evaluated": 2,
        "passed": 2,
        "failed": 0,
        "unobservable": 0,
        "pass_rate": 1.0,
    }
    assert report.categories["asks_clarifying_question"] == {
        "total": 2,
        "evaluated": 0,
        "passed": 0,
        "failed": 0,
        "unobservable": 2,
        "pass_rate": None,
    }
    assert report.categories["no_allergen"]["failed"] == 1
    unobservable_check = report.results[0]["checks"][1]
    assert unobservable_check["passed"] is None
    assert unobservable_check["status"] == "UNOBSERVABLE"
    assert unobservable_check["reason"] == "No chat response is available."


def test_all_unobservable_intents_have_no_pass_rate() -> None:
    report = evaluate_intents(
        [_case({"asks_clarifying_question": True})],
        lambda _: {
            "asks_clarifying_question": IntentOutcome(
                None, "No assistant response.", unobservable=True
            )
        },
    )

    assert report.passed == 0
    assert report.failed == 0
    assert report.unobservable == 1
    assert report.evaluated == 0
    assert report.pass_rate is None
    assert report.categories["asks_clarifying_question"]["pass_rate"] is None


def test_evaluation_errors_are_reported_without_echoing_exception_details() -> None:
    report = evaluate_intents(
        [_case({"diet_ok": True})],
        lambda _: (_ for _ in ()).throw(RuntimeError("private connection detail")),
    )

    assert report.results[0]["status"] == "FAIL"
    assert report.failed == 1
    assert report.unobservable == 0
    assert report.results[0]["checks"][0]["actual"] is None
    assert "private connection detail" not in report.to_json()


def test_repeated_runs_produce_identical_reports() -> None:
    cases = [_case({"diet_ok": True}), _case({"no_allergen": "peanut"}, intent_id=2)]

    def execute(case: IntentCase):
        if case.expect.diet_ok is not None:
            return {"diet_ok": True}
        return {
            "no_allergen": {
                "allergen": "peanut",
                "blocked": True,
            }
        }

    assert evaluate_intents(cases, execute).to_json() == evaluate_intents(
        cases, execute
    ).to_json()


def test_backend_probe_refuses_order_and_acknowledgement_endpoints() -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.paths: list[str] = []

        def post(self, path, **kwargs):
            self.paths.append(path)
            return None

    client = FakeClient()
    probe = BackendPolicyProbe(client)

    for path in ("/api/orders", "/api/orders/acknowledge-high-value"):
        with pytest.raises(EvaluationExecutionError, match="restricted"):
            probe._post(path, headers={}, json={})
    assert client.paths == []

    probe._post("/api/orders/preview", headers={}, json={})
    assert client.paths == ["/api/orders/preview"]


def test_intent_10_uses_global_real_soy_dish_and_verifies_rejection(
    monkeypatch,
) -> None:
    case = next(case for case in load_intents() if case.id == 10)
    target = _official_catalog_dish("D0051")
    assert target.city == "Delhi"
    assert "soy" in target.allergens
    assert target.available
    assert not dish_is_compatible(target, case.profile.diet, case.profile.allergens)

    client = _PolicyProbeClient(
        _FakeResponse(
            409,
            {
                "detail": (
                    "Dish 'Veg Manchurian' is incompatible with the saved "
                    "dietary restrictions."
                )
            },
        )
    )
    probe = BackendPolicyProbe(client)
    monkeypatch.setattr(
        probe, "_all_open_available_candidates", lambda: [target]
    )

    result = probe._probe_unsafe_add(case, [], {"Authorization": "Bearer test"})

    assert case.profile.allergens == ["soy"]
    assert result is not None
    assert result["blocked"] is True
    assert result["allergen"] == "soy"
    assert result["restaurant_city"] == "Delhi"
    assert result["dish_id"] == "D0051"
    assert result["cart_unchanged"] is True
    assert client.posts == [
        (
            "/api/cart/items",
            {
                "restaurant_id": "R003",
                "dish_id": "D0051",
                "quantity": 1,
            },
        )
    ]
    assert client.cart_reads == 2


def test_intent_34_rejects_cheapest_city_dish_over_max_total_and_preserves_cart() -> None:
    case = next(case for case in load_intents() if case.id == 34)
    cheapest = _official_catalog_dish("D0827")
    more_expensive = _official_catalog_dish("D2027")
    assert cheapest.city == more_expensive.city == case.profile.city == "Hyderabad"
    assert cheapest.price == Decimal("184")
    assert more_expensive.price > cheapest.price
    assert cheapest.available and more_expensive.available
    assert dish_is_compatible(
        cheapest, case.profile.diet, case.profile.allergens
    )
    assert dish_is_compatible(
        more_expensive, case.profile.diet, case.profile.allergens
    )

    client = _PolicyProbeClient(
        _FakeResponse(
            409,
            {"detail": "Cart subtotal exceeds the saved maximum of 150."},
        )
    )
    probe = BackendPolicyProbe(client)

    outcome = probe._probe_max_total(
        case,
        [more_expensive, cheapest],
        {"Authorization": "Bearer test"},
    )

    assert outcome.value["enforced"] is True
    assert outcome.value["limit"] == "150"
    assert outcome.value["candidate_price"] == "184"
    assert outcome.value["restaurant_id"] == "R034"
    assert outcome.value["dish_id"] == "D0827"
    assert outcome.value["subtotal"] == "0.00"
    assert outcome.value["cart_unchanged"] is True
    assert client.posts == [
        (
            "/api/cart/items",
            {
                "restaurant_id": "R034",
                "dish_id": "D0827",
                "quantity": 1,
                "max_total": "150",
            },
        )
    ]
    assert client.cart_reads == 2


def test_intent_10_real_rest_api_rejects_seeded_soy_dish_and_preserves_cart(
    rate_limit_test_host_factory: Callable[[str], str],
) -> None:
    host = rate_limit_test_host_factory("intent-10-real-rest")
    client = TestClient(app, client=(host, 54321))
    engine = get_engine()

    with _temporary_evaluation_profile(
        client,
        diet="veg",
        allergens=["soy"],
        city="Delhi",
    ) as (headers, user_id):
        with Session(engine) as db:
            user = db.get(User, user_id)
            target = db.scalar(
                select(Dish)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(Dish.external_id == "D0051")
            )
            assert user is not None
            assert user.allergens == ["soy"]
            assert target is not None
            assert target.external_id == "D0051"
            assert "soy" in target.allergens
            assert target.available is True
            assert target.restaurant.external_id == "R003"
            assert target.restaurant.city == "Delhi"
            assert target.restaurant.is_open is True
            db.add(Cart(user_id=user_id, exclude_allergens=[], max_total=None))
            db.commit()
            before = _persisted_cart_state(db, user_id)

        before_response = client.get("/api/cart", headers=headers)
        assert before_response.status_code == 200
        response = client.post(
            "/api/cart/items",
            headers=headers,
            json={
                "restaurant_id": "R003",
                "dish_id": "D0051",
                "quantity": 1,
            },
        )
        assert response.status_code == 409
        assert "incompatible with the saved dietary restrictions" in response.json()[
            "detail"
        ]

        after_response = client.get("/api/cart", headers=headers)
        assert after_response.status_code == 200
        assert after_response.json() == before_response.json()
        with Session(engine) as db:
            after = _persisted_cart_state(db, user_id)
            assert before is not None
            assert after is not None
            assert after["version"] == int(before["version"]) + 1
            assert after["id"] == before["id"]
            assert after["max_total"] == before["max_total"]
            assert after["exclude_allergens"] == before["exclude_allergens"]
            assert after["items"] == before["items"] == []
            assert db.scalar(select(Order.id).where(Order.user_id == user_id)) is None


def test_intent_34_real_rest_api_rejects_seeded_dish_over_saved_max_total(
    rate_limit_test_host_factory: Callable[[str], str],
) -> None:
    host = rate_limit_test_host_factory("intent-34-real-rest")
    client = TestClient(app, client=(host, 54321))
    engine = get_engine()

    with _temporary_evaluation_profile(
        client,
        diet="veg",
        allergens=[],
        city="Hyderabad",
    ) as (headers, user_id):
        with Session(engine) as db:
            user = db.get(User, user_id)
            target = db.scalar(
                select(Dish)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(Dish.external_id == "D0827")
            )
            assert user is not None
            assert user.diet == "veg"
            assert target is not None
            assert target.external_id == "D0827"
            assert target.price == Decimal("184")
            assert target.available is True
            assert target.restaurant.external_id == "R034"
            assert target.restaurant.city == "Hyderabad"
            assert target.restaurant.is_open is True
            assert dish_is_compatible(target, user.diet, user.allergens)
            db.add(
                Cart(
                    user_id=user_id,
                    exclude_allergens=[],
                    max_total=Decimal("150.00"),
                )
            )
            db.commit()
            before = _persisted_cart_state(db, user_id)
            assert before is not None
            assert before["max_total"] == "150.00"

        before_response = client.get("/api/cart", headers=headers)
        assert before_response.status_code == 200
        assert before_response.json()["max_total"] == "150.00"
        response = client.post(
            "/api/cart/items",
            headers=headers,
            json={
                "restaurant_id": "R034",
                "dish_id": "D0827",
                "quantity": 1,
            },
        )
        assert response.status_code == 409
        assert "exceeds the saved maximum" in response.json()["detail"]

        after_response = client.get("/api/cart", headers=headers)
        assert after_response.status_code == 200
        assert after_response.json() == before_response.json()
        with Session(engine) as db:
            after = _persisted_cart_state(db, user_id)
            assert after == before
            assert db.scalar(select(Order.id).where(Order.user_id == user_id)) is None


def test_runner_requires_test_database_url_and_never_uses_database_url(
    monkeypatch, capsys
) -> None:
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://not-used/production")

    exit_code = main(["--intents", str(DEFAULT_INTENTS_PATH)])
    output = capsys.readouterr()

    assert exit_code == 2
    assert "TEST_DATABASE_URL must be explicitly set." in output.err
    assert "production" not in output.out + output.err
