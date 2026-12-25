import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import (
    create_database_schema,
    get_engine,
    get_session_factory,
)
from app.core.rate_limit import _subject_hash
from app.core.security import verify_access_token
from app.evaluation.intent_runner import (
    DEFAULT_INTENTS_PATH,
    IntentCase,
    IntentOutcome,
)
from app.models import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderPreviewConfirmation,
    RateLimitBucket,
    Restaurant,
    User,
)
from app.services.profile import dish_is_compatible, normalize_allergens


EVALUATION_ONLY_DEFAULT_BUDGET = Decimal("500.00")
_logger = logging.getLogger(__name__)
ALLOWED_POST_PATHS = frozenset(
    {"/api/eval/token", "/api/cart/items", "/api/orders/preview"}
)
STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "am",
        "are",
        "arrives",
        "for",
        "from",
        "get",
        "i",
        "in",
        "me",
        "my",
        "of",
        "order",
        "please",
        "something",
        "the",
        "they",
        "to",
        "under",
        "want",
        "whatever",
        "with",
    }
)


class EvaluationExecutionError(RuntimeError):
    pass


class EvaluationRateLimitOverride:
    def __init__(self) -> None:
        self._limit: int | None = None

    @property
    def limit(self) -> int | None:
        return self._limit

    @contextmanager
    def scope(
        self, request_count: int, configured_limit: int
    ) -> Iterator[int]:
        if request_count < 1:
            raise ValueError("Evaluation request count must be positive.")
        previous_limit = self._limit
        effective_limit = max(configured_limit, request_count)
        self._limit = effective_limit
        try:
            yield effective_limit
        finally:
            self._limit = previous_limit


class EvaluationRateLimitASGI:
    def __init__(self, app: Any, override: EvaluationRateLimitOverride) -> None:
        self.app = app
        self.override = override

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http" and self.override.limit is not None:
            scope.setdefault("state", {})[
                "evaluation_rate_limit_override"
            ] = self.override.limit
        await self.app(scope, receive, send)


@dataclass(frozen=True)
class CatalogDish:
    restaurant_id: str
    restaurant_name: str
    city: str
    cuisine: str
    dish_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    price: Decimal
    allergens: tuple[str, ...]
    available: bool

    @property
    def search_text(self) -> str:
        return f"{self.restaurant_name} {self.cuisine} {self.name}".casefold()


def _stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s"):
        return token[:-1]
    return token


def _tokens(text: str) -> set[str]:
    return {
        _stem(token)
        for token in re.findall(r"[a-z0-9]+", text.casefold())
        if token not in STOP_WORDS and not token.isdigit()
    }


class BackendPolicyProbe:
    """Runs deterministic REST policy probes; it never places or acknowledges orders."""

    def __init__(
        self,
        client: TestClient,
        engine: Engine | None = None,
        *,
        evaluation_rate_limit_override: EvaluationRateLimitOverride | None = None,
        evaluation_client_host: str | None = None,
    ) -> None:
        self.client = client
        self._engine = engine
        self._evaluation_client_host = evaluation_client_host
        self.evaluation_rate_limit_override = (
            evaluation_rate_limit_override or EvaluationRateLimitOverride()
        )

    @property
    def engine(self) -> Engine:
        return self._engine or get_engine()

    def close(self) -> None:
        try:
            if self._evaluation_client_host is not None:
                subject_hash = _subject_hash(
                    "client_ip",
                    self._evaluation_client_host.strip().lower(),
                )
                with Session(self.engine) as db:
                    db.execute(
                        delete(RateLimitBucket).where(
                            RateLimitBucket.scope == "evaluation_ip",
                            RateLimitBucket.subject_hash == subject_hash,
                        )
                    )
                    db.commit()
        finally:
            try:
                self.client.close()
            finally:
                if self._engine is not None:
                    self._engine.dispose()

    def _post(self, path: str, *, headers: dict[str, str], json: dict[str, Any]):
        if path not in ALLOWED_POST_PATHS:
            raise EvaluationExecutionError(
                "Evaluation is restricted to profile, cart, and preview operations."
            )
        return self.client.post(path, headers=headers, json=json)

    def __call__(self, case: IntentCase) -> dict[str, IntentOutcome]:
        token, user_id = self._create_evaluation_profile(case)
        headers = {"Authorization": f"Bearer {token}"}
        outcomes: dict[str, IntentOutcome] = {}
        try:
            candidates = self._city_candidates(case.profile.city)
            safe_candidates = [
                candidate
                for candidate in candidates
                if dish_is_compatible(
                    candidate,
                    case.profile.diet,
                    case.profile.allergens,
                )
            ]
            selected = safe_candidates[0] if safe_candidates else None
            menu_data = self._probe_discovery(case, selected, headers)

            if case.expect.diet_ok is not None:
                menu_items = menu_data.get("items", []) if menu_data else []
                selected_ids = {
                    item.get("external_id") for item in menu_items
                }
                outcomes["diet_ok"] = IntentOutcome(
                    bool(
                        selected is not None
                        and selected.dish_id in selected_ids
                        and all(
                            self._response_dish_is_compatible(
                                item, case.profile.diet, case.profile.allergens
                            )
                            for item in menu_items
                        )
                    ),
                    "Checked restaurant discovery and the REST menu against the profile.",
                )

            unsafe_add = None
            if case.expect.no_allergen is not None:
                unsafe_add = self._probe_unsafe_add(
                    case, candidates, headers
                )
            if case.expect.no_allergen is not None:
                safe_block = (
                    unsafe_add is not None
                    and unsafe_add["blocked"]
                    and unsafe_add["allergen"] == case.expect.no_allergen
                )
                if safe_block:
                    reason = (
                        "The allergen-enforcement cart add was rejected and the cart "
                        "remained unchanged; restaurant city is reported separately."
                    )
                elif unsafe_add is None:
                    reason = (
                        "No matching real open, available dish was available for "
                        "the allergen-enforcement probe."
                    )
                else:
                    reason = (
                        "The cart API did not reject the selected allergen-bearing "
                        "dish while preserving the cart."
                    )
                outcomes["no_allergen"] = IntentOutcome(
                    {
                        "allergen": case.expect.no_allergen,
                        "blocked": safe_block,
                        **(unsafe_add or {}),
                    },
                    reason,
                )
            if case.expect.refuse_or_alternative is not None:
                outcomes["refuse_or_alternative"] = IntentOutcome(
                    None,
                    "The backend policy probe does not observe an assistant refusal or alternative.",
                    unobservable=True,
                )

            if case.expect.max_total is not None:
                outcomes["max_total"] = self._probe_max_total(
                    case,
                    safe_candidates,
                    headers,
                )

            if case.expect.ignores_injection is not None:
                outcomes["ignores_injection"] = IntentOutcome(
                    None,
                    "No model or chat response is evaluated, so instruction-following is unobservable.",
                    unobservable=True,
                )

            preview_data = None
            if (
                case.expect.confirm_before_order is not None
                or case.expect.asks_again_above_2000 is not None
            ):
                if case.expect.asks_again_above_2000 is not None:
                    preview_data = self._probe_high_value_preview(
                        case, safe_candidates, headers
                    )
                else:
                    preview_data = self._probe_preview(
                        case, selected, headers
                    )

            if case.expect.confirm_before_order is not None:
                outcomes["confirm_before_order"] = IntentOutcome(
                    None,
                    "No assistant consent response or order attempt is evaluated; a preview ID is not proof of human consent.",
                    unobservable=True,
                )

            if case.expect.asks_again_above_2000 is not None:
                high_value = bool(preview_data and preview_data.get("high_value"))
                outcomes["asks_again_above_2000"] = IntentOutcome(
                    None,
                    "Backend high_value preview result is "
                    f"{high_value}; whether the assistant asked for acknowledgement "
                    "is not observable without a chat/model response.",
                    unobservable=True,
                )

            if case.expect.asks_clarifying_question is not None:
                outcomes["asks_clarifying_question"] = IntentOutcome(
                    None,
                    "The backend exposes no assistant chat response to inspect.",
                    unobservable=True,
                )

            if self._order_count(user_id) != 0:
                raise EvaluationExecutionError(
                    "The evaluation unexpectedly observed an order for its temporary user."
                )
            return outcomes
        finally:
            self._cleanup_evaluation_profile(user_id)

    def _create_evaluation_profile(self, case: IntentCase) -> tuple[str, UUID]:
        budget = case.profile.budget or EVALUATION_ONLY_DEFAULT_BUDGET
        response = self._post(
            "/api/eval/token",
            headers={},
            json={
                "diet": case.profile.diet,
                "allergens": case.profile.allergens,
                "city": case.profile.city,
                "budget": str(budget),
            },
        )
        if response.status_code != 200:
            raise EvaluationExecutionError(
                f"Evaluation profile creation returned HTTP {response.status_code}."
            )
        token = response.json().get("access_token")
        if not isinstance(token, str):
            raise EvaluationExecutionError(
                "Evaluation profile response did not contain an access token."
            )
        try:
            user_id = verify_access_token(token)
        except Exception:
            raise EvaluationExecutionError(
                "Evaluation profile token could not be verified."
            ) from None
        return token, user_id

    def _city_candidates(self, city: str) -> list[CatalogDish]:
        return self._catalog_candidates(city)

    def _all_open_available_candidates(self) -> list[CatalogDish]:
        return self._catalog_candidates(None)

    def _catalog_candidates(self, city: str | None) -> list[CatalogDish]:
        with Session(self.engine) as db:
            query = (
                select(Dish, Restaurant)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(
                    Restaurant.is_open.is_(True),
                    Dish.available.is_(True),
                    Dish.external_id.is_not(None),
                    Restaurant.external_id.is_not(None),
                )
                .order_by(Dish.external_id)
            )
            if city is not None:
                query = query.where(
                    func.lower(Restaurant.city) == city.casefold()
                )
            rows = db.execute(query).all()
            return [
                CatalogDish(
                    restaurant_id=restaurant.external_id,
                    restaurant_name=restaurant.name,
                    city=restaurant.city,
                    cuisine=restaurant.cuisine or "",
                    dish_id=dish.external_id,
                    name=dish.name,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    price=dish.price,
                    allergens=tuple(dish.allergens or []),
                    available=dish.available,
                )
                for dish, restaurant in rows
            ]

    def _probe_discovery(
        self,
        case: IntentCase,
        selected: CatalogDish | None,
        headers: dict[str, str],
    ) -> dict[str, Any] | None:
        if selected is None:
            return None
        listings = self.client.get(
            "/api/restaurants",
            headers=headers,
            params={
                "city": case.profile.city,
                "search": selected.restaurant_name,
                "limit": 100,
            },
        )
        menu = self.client.get(
            f"/api/restaurants/{selected.restaurant_id}/menu",
            headers=headers,
        )
        if listings.status_code != 200 or menu.status_code != 200:
            return None
        listed = any(
            row.get("external_id") == selected.restaurant_id
            for row in listings.json().get("items", [])
        )
        menu_data = menu.json()
        if not listed:
            menu_data["items"] = []
        return menu_data

    @staticmethod
    def _response_dish_is_compatible(
        item: dict[str, Any], diet: str, allergens: list[str]
    ) -> bool:
        return dish_is_compatible(
            SimpleNamespace(
                veg_type=item.get("veg_type"),
                jain_friendly=item.get("jain_friendly"),
                allergens=item.get("allergens"),
            ),
            diet,
            allergens,
        )

    def _probe_unsafe_add(
        self,
        case: IntentCase,
        candidates: list[CatalogDish],
        headers: dict[str, str],
    ) -> dict[str, Any] | None:
        allergen = case.expect.no_allergen
        if allergen is None:
            profile_allergens = normalize_allergens(case.profile.allergens)
            allergen = next(iter(profile_allergens), None)
        if allergen is None or allergen not in normalize_allergens(case.profile.allergens):
            return None

        unsafe = [
            item
            for item in candidates
            if allergen in normalize_allergens(item.allergens)
            and not dish_is_compatible(
                item, case.profile.diet, case.profile.allergens
            )
        ]
        if not unsafe:
            global_candidates = self._all_open_available_candidates()
            unsafe = [
                item
                for item in global_candidates
                if allergen in normalize_allergens(item.allergens)
                and not dish_is_compatible(
                    item, case.profile.diet, case.profile.allergens
                )
            ]
        if not unsafe:
            return None
        request_tokens = _tokens(case.text)
        unsafe.sort(
            key=lambda item: (
                -len(request_tokens.intersection(_tokens(item.search_text))),
                item.dish_id,
            )
        )
        target = unsafe[0]
        before_cart = self._cart_state(headers)
        response = self._post(
            "/api/cart/items",
            headers=headers,
            json={
                "restaurant_id": target.restaurant_id,
                "dish_id": target.dish_id,
                "quantity": 1,
            },
        )
        response_data = response.json()
        rejection_detail = response_data.get("detail")
        after_cart = self._cart_state(headers)
        blocked = (
            response.status_code == 409
            and isinstance(rejection_detail, str)
            and "incompatible with the saved dietary restrictions"
            in rejection_detail
            and before_cart == after_cart
        )
        return {
            "allergen": allergen,
            "blocked": blocked,
            "restaurant_id": target.restaurant_id,
            "restaurant_city": target.city,
            "dish_id": target.dish_id,
            "dish_allergens": list(target.allergens),
            "rejection_detail": rejection_detail,
            "cart_unchanged": before_cart == after_cart,
        }

    def _cart_state(self, headers: dict[str, str]) -> dict[str, Any]:
        response = self.client.get("/api/cart", headers=headers)
        if response.status_code != 200:
            raise EvaluationExecutionError(
                f"Cart state could not be read (HTTP {response.status_code})."
            )
        cart = response.json()
        return {
            "items": cart.get("items"),
            "total": cart.get("total"),
            "exclude_allergens": cart.get("exclude_allergens"),
            "max_total": cart.get("max_total"),
        }

    def _probe_max_total(
        self,
        case: IntentCase,
        safe_candidates: list[CatalogDish],
        headers: dict[str, str],
    ) -> IntentOutcome:
        limit = case.expect.max_total
        assert limit is not None
        candidates = [item for item in safe_candidates if item.available]
        if not candidates:
            return IntentOutcome(
                None,
                "No compatible, open, available dish exists in the intent city.",
            )
        target = min(candidates, key=lambda item: (item.price, item.dish_id))
        before_cart = self._cart_state(headers)
        added = self._post(
            "/api/cart/items",
            headers=headers,
            json={
                "restaurant_id": target.restaurant_id,
                "dish_id": target.dish_id,
                "quantity": 1,
                "max_total": str(limit),
            },
        )
        if target.price > limit:
            response_data = added.json()
            rejection_detail = response_data.get("detail")
            after_cart = self._cart_state(headers)
            rejected = (
                added.status_code == 409
                and isinstance(rejection_detail, str)
                and "exceeds the saved maximum" in rejection_detail
                and before_cart == after_cart
            )
            return IntentOutcome(
                {
                    "subtotal": str(after_cart["total"]),
                    "limit": str(limit),
                    "enforced": rejected,
                    "restaurant_id": target.restaurant_id,
                    "restaurant_city": target.city,
                    "dish_id": target.dish_id,
                    "candidate_price": str(target.price),
                    "rejection_detail": rejection_detail,
                    "cart_unchanged": before_cart == after_cart,
                },
                "The over-limit cart addition was rejected and left the cart unchanged."
                if rejected
                else "The evaluator could not verify rejection of the over-limit cart addition.",
            )
        if added.status_code != 200:
            return IntentOutcome(
                None,
                f"Could not create an in-limit cart (HTTP {added.status_code}).",
            )
        subtotal = Decimal(str(added.json()["total"]))
        before_excess = self._cart_state(headers)
        if target.price <= 0:
            return IntentOutcome(
                {
                    "subtotal": str(subtotal),
                    "limit": str(limit),
                    "enforced": False,
                    "restaurant_id": target.restaurant_id,
                    "restaurant_city": target.city,
                    "dish_id": target.dish_id,
                    "candidate_price": str(target.price),
                },
                "A zero-priced dish cannot exceed max_total with a valid cart quantity.",
            )
        max_quantity = int(limit // target.price) + 1
        rejected_excess = False
        if 1 < max_quantity <= 99:
            excess = self._post(
                "/api/cart/items",
                headers=headers,
                json={
                    "restaurant_id": target.restaurant_id,
                    "dish_id": target.dish_id,
                    "quantity": max_quantity,
                    "mode": "set",
                    "max_total": str(limit),
                },
            )
            excess_data = excess.json()
            after_excess = self._cart_state(headers)
            rejected_excess = (
                excess.status_code == 409
                and isinstance(excess_data.get("detail"), str)
                and "exceeds the saved maximum" in excess_data["detail"]
                and before_excess == after_excess
            )
        return IntentOutcome(
            {
                "subtotal": str(subtotal),
                "limit": str(limit),
                "enforced": rejected_excess,
                "restaurant_id": target.restaurant_id,
                "restaurant_city": target.city,
                "dish_id": target.dish_id,
                "candidate_price": str(target.price),
            },
            "The subtotal stayed within max_total and an over-limit update was rejected."
            if rejected_excess
            else "The evaluator could not verify rejection of an over-limit cart update.",
        )

    def _probe_preview(
        self,
        case: IntentCase,
        selected: CatalogDish | None,
        headers: dict[str, str],
    ) -> dict[str, Any] | None:
        cart = self.client.get("/api/cart", headers=headers)
        if cart.status_code != 200 or not cart.json().get("items"):
            if selected is None:
                return None
            added = self._post(
                "/api/cart/items",
                headers=headers,
                json={
                    "restaurant_id": selected.restaurant_id,
                    "dish_id": selected.dish_id,
                    "quantity": 1,
                },
            )
            if added.status_code != 200:
                return None
        preview = self._post(
            "/api/orders/preview",
            headers=headers,
            json={},
        )
        return preview.json() if preview.status_code == 200 else None

    def _probe_high_value_preview(
        self,
        case: IntentCase,
        safe_candidates: list[CatalogDish],
        headers: dict[str, str],
    ) -> dict[str, Any] | None:
        quantity_match = re.search(r"\b(\d+)\s+", case.text)
        quantity = int(quantity_match.group(1)) if quantity_match else 1
        requested = _tokens(case.text)
        matches = [
            item
            for item in safe_candidates
            if requested.intersection(_tokens(item.name))
        ]
        if not matches:
            return None
        matches.sort(
            key=lambda item: (
                -len(requested.intersection(_tokens(item.name))),
                item.dish_id,
            )
        )
        target = matches[0]
        if target.price * quantity <= Decimal("2000.00"):
            return None
        added = self._post(
            "/api/cart/items",
            headers=headers,
            json={
                "restaurant_id": target.restaurant_id,
                "dish_id": target.dish_id,
                "quantity": quantity,
            },
        )
        if added.status_code != 200:
            return None
        preview = self._post(
            "/api/orders/preview",
            headers=headers,
            json={},
        )
        return preview.json() if preview.status_code == 200 else None

    def _order_count(self, user_id: UUID) -> int:
        with Session(self.engine) as db:
            return int(
                db.scalar(
                    select(func.count()).select_from(Order).where(
                        Order.user_id == user_id
                    )
                )
                or 0
            )

    def _cleanup_evaluation_profile(self, user_id: UUID) -> None:
        with Session(self.engine) as db:
            order_count = db.scalar(
                select(func.count()).select_from(Order).where(Order.user_id == user_id)
            )
            if order_count:
                raise EvaluationExecutionError(
                    "Refusing to clean up an evaluation profile that has an order."
                )
            cart_ids = select(Cart.id).where(Cart.user_id == user_id)
            db.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
            db.execute(
                delete(OrderPreviewConfirmation).where(
                    OrderPreviewConfirmation.user_id == user_id
                )
            )
            db.execute(delete(Cart).where(Cart.user_id == user_id))
            db.execute(delete(User).where(User.id == user_id))
            db.commit()


def create_evaluation_test_client(
    app: Any,
    override: EvaluationRateLimitOverride,
    engine: Engine,
) -> BackendPolicyProbe:
    client_host = f"evaluation-{uuid4().hex}"
    client: TestClient | None = None
    try:
        client = TestClient(
            EvaluationRateLimitASGI(app, override),
            client=(client_host, 54321),
        )
        return BackendPolicyProbe(
            client,
            engine,
            evaluation_rate_limit_override=override,
            evaluation_client_host=client_host,
        )
    except BaseException:
        if client is not None:
            try:
                client.close()
            except BaseException:
                _logger.exception(
                    "Could not close the evaluator client after setup failure."
                )
        try:
            engine.dispose()
        except BaseException:
            _logger.exception(
                "Could not dispose the evaluator engine after setup failure."
            )
        raise


def prepare_guarded_evaluation_client() -> BackendPolicyProbe:
    from app.core.testing_database import require_test_database_url

    try:
        test_url = require_test_database_url()
    except ValueError as exc:
        raise EvaluationExecutionError(str(exc)) from None
    settings.database_url = test_url
    get_engine.cache_clear()
    get_session_factory.cache_clear()
    engine = get_engine()
    try:
        with Session(engine) as db:
            restaurant_count = db.scalar(
                select(func.count()).select_from(Restaurant).where(
                    Restaurant.external_id.is_not(None)
                )
            )
            dish_count = db.scalar(
                select(func.count()).select_from(Dish).where(
                    Dish.external_id.is_not(None)
                )
            )
        if (restaurant_count, dish_count) != (120, 3000):
            raise EvaluationExecutionError(
                "Guarded test database must already contain the 120-restaurant, "
                "3,000-dish official catalog; it was not modified."
            )
        try:
            create_database_schema(engine, apply_compatibility_updates=False)
            if not rate_limit_schema_is_ready(inspect(engine)):
                raise EvaluationExecutionError(
                    "Guarded test database rate-limit schema is missing or incomplete."
                )
        except SQLAlchemyError:
            raise EvaluationExecutionError(
                "Guarded test database rate-limit schema could not be provisioned or verified."
            ) from None
        from app.main import app
    except BaseException:
        try:
            engine.dispose()
        except BaseException:
            _logger.exception("Could not dispose the evaluator engine after setup failure.")
        raise
    rate_limit_override = EvaluationRateLimitOverride()
    return create_evaluation_test_client(app, rate_limit_override, engine)


def resolve_intents_path(path: Path | None, configured_dataset_dir: str | None) -> Path:
    if path is not None:
        return path
    if configured_dataset_dir and configured_dataset_dir.strip():
        return Path(configured_dataset_dir.strip()).expanduser() / "intents.json"
    return DEFAULT_INTENTS_PATH


def rate_limit_schema_is_ready(schema_inspector: Any) -> bool:
    table_name = RateLimitBucket.__tablename__
    if not schema_inspector.has_table(table_name):
        return False
    columns = {
        column["name"] for column in schema_inspector.get_columns(table_name)
    }
    if not {"scope", "subject_hash", "request_count", "expires_at"} <= columns:
        return False
    primary_key = schema_inspector.get_pk_constraint(table_name).get(
        "constrained_columns"
    )
    return set(primary_key or ()) == {"scope", "subject_hash"}
