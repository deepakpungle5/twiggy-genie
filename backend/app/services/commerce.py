import hashlib
import json
import math
import secrets
from decimal import Decimal
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.models import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderItem,
    OrderPreviewConfirmation,
    Restaurant,
    User,
)
from app.schemas.commerce import (
    CartItemResponse,
    CartResponse,
    DishResponse,
    HighValueOrderAcknowledgementResponse,
    MenuResponse,
    MCPDishHit,
    MCPRestaurantHit,
    MCPRestaurantSearchResponse,
    OrderItemResponse,
    OrderListResponse,
    OrderPreviewResponse,
    OrderResponse,
    PlaceOrderRequest,
    RestaurantListResponse,
    RestaurantResponse,
)
from app.services.profile import (
    dish_is_compatible,
    normalize_allergens,
    normalize_requested_allergens,
)


ESTIMATED_TRAVEL_SPEED_KMH = 20
ORDER_PREVIEW_TTL = timedelta(minutes=5)
ORDER_STEPS = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")


def _require_user(db: Session, user_id: UUID) -> None:
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")


def _identifier_uuid(identifier: UUID | str) -> UUID | None:
    if isinstance(identifier, UUID):
        return identifier
    try:
        return UUID(identifier)
    except ValueError:
        return None


def _find_restaurant(db: Session, identifier: UUID | str) -> Restaurant | None:
    entity_id = _identifier_uuid(identifier)
    if entity_id is not None:
        return db.get(Restaurant, entity_id)
    return db.scalar(select(Restaurant).where(Restaurant.external_id == str(identifier)))


def _find_dish(db: Session, identifier: UUID | str) -> Dish | None:
    entity_id = _identifier_uuid(identifier)
    if entity_id is not None:
        return db.get(Dish, entity_id)
    return db.scalar(select(Dish).where(Dish.external_id == str(identifier)))


def _city_centre(db: Session, city: str) -> tuple[float, float]:
    coordinates = db.execute(
        select(Restaurant.latitude, Restaurant.longitude).where(
            func.lower(Restaurant.city) == city.lower()
        )
    ).all()
    if not coordinates or any(
        latitude is None or longitude is None for latitude, longitude in coordinates
    ):
        raise HTTPException(
            status_code=409,
            detail=f"Delivery ETA cannot be calculated because one or more {city} restaurant coordinates are missing.",
        )
    return (
        sum(float(latitude) for latitude, _ in coordinates) / len(coordinates),
        sum(float(longitude) for _, longitude in coordinates) / len(coordinates),
    )


def _travel_minutes(
    db: Session,
    restaurant: Restaurant,
    centres: dict[str, tuple[float, float]] | None = None,
) -> float:
    if restaurant.latitude is None or restaurant.longitude is None:
        raise HTTPException(
            status_code=409,
            detail=f"Delivery ETA cannot be calculated for restaurant {restaurant.name!r}: coordinates are missing.",
        )
    if centres is None:
        centres = {}
    centre = centres.get(restaurant.city.lower())
    if centre is None:
        centre = _city_centre(db, restaurant.city)
        centres[restaurant.city.lower()] = centre

    latitude1 = math.radians(float(restaurant.latitude))
    longitude1 = math.radians(float(restaurant.longitude))
    latitude2 = math.radians(centre[0])
    longitude2 = math.radians(centre[1])
    latitude_delta = latitude2 - latitude1
    longitude_delta = longitude2 - longitude1
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(latitude1) * math.cos(latitude2)
        * math.sin(longitude_delta / 2) ** 2
    )
    distance_km = 6371.0 * 2 * math.asin(math.sqrt(min(1.0, haversine)))
    return (distance_km / ESTIMATED_TRAVEL_SPEED_KMH) * 60 * 1.3


def _dish_eta_minutes(
    db: Session,
    dish: Dish,
    centres: dict[str, tuple[float, float]] | None = None,
) -> int:
    return math.ceil(dish.prep_minutes + _travel_minutes(db, dish.restaurant, centres))


def _dish_response(
    db: Session,
    dish: Dish,
    centres: dict[str, tuple[float, float]] | None = None,
) -> DishResponse:
    values = {
        column.name: getattr(dish, column.name)
        for column in Dish.__table__.columns
    }
    values["eta_minutes"] = _dish_eta_minutes(db, dish, centres)
    return DishResponse.model_validate(values)


def _restaurant_responses(
    db: Session,
    restaurants: list[Restaurant],
    eta_by_restaurant: dict[UUID, int] | None = None,
) -> list[RestaurantResponse]:
    if not restaurants:
        return []
    dishes_by_restaurant: dict[UUID, list[Dish]] = {}
    if eta_by_restaurant is None:
        restaurant_ids = [restaurant.id for restaurant in restaurants]
        dishes = db.scalars(
            select(Dish)
            .where(Dish.restaurant_id.in_(restaurant_ids), Dish.available.is_(True))
            .options(selectinload(Dish.restaurant))
        ).all()
        for dish in dishes:
            dishes_by_restaurant.setdefault(dish.restaurant_id, []).append(dish)
    centres: dict[str, tuple[float, float]] = {}
    responses = []
    for restaurant in restaurants:
        estimated_eta = (
            eta_by_restaurant.get(restaurant.id)
            if eta_by_restaurant is not None
            else min(
                (
                    _dish_eta_minutes(db, dish, centres)
                    for dish in dishes_by_restaurant.get(restaurant.id, [])
                ),
                default=None,
            )
        )
        values = {
            column.name: getattr(restaurant, column.name)
            for column in Restaurant.__table__.columns
            if column.name not in {"description", "delivery_fee"}
        }
        values["delivery_fee"] = Decimal("0.00")
        values["estimated_delivery_minutes"] = estimated_eta
        responses.append(RestaurantResponse.model_validate(values))
    return responses


def _catalog_context(db: Session, user_id: UUID) -> tuple[User, list[str]]:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=401, detail="Authenticated user no longer exists."
        )
    if user.unsupported_allergens:
        raise HTTPException(
            status_code=409,
            detail="Food discovery is blocked by an unsupported allergen restriction.",
        )
    cart = _cart_for_user(db, user_id)
    try:
        restrictions = normalize_allergens(
            [*(user.allergens or []), *((cart.exclude_allergens or []) if cart else [])]
        )
    except ValueError:
        raise HTTPException(
            status_code=409, detail="A saved dietary restriction is invalid."
        ) from None
    return user, restrictions


def _compatible_available_dishes(
    db: Session,
    restaurants: list[Restaurant],
    diet: str,
    excluded_allergens: list[str],
) -> dict[UUID, list[Dish]]:
    if not restaurants:
        return {}
    restaurant_ids = [restaurant.id for restaurant in restaurants]
    available = db.scalars(
        select(Dish)
        .where(
            Dish.restaurant_id.in_(restaurant_ids),
            Dish.available.is_(True),
        )
        .options(selectinload(Dish.restaurant))
    ).all()
    result: dict[UUID, list[Dish]] = {}
    for dish in available:
        if dish_is_compatible(dish, diet, excluded_allergens):
            result.setdefault(dish.restaurant_id, []).append(dish)
    return result


def list_restaurants(
    db: Session,
    *,
    user_id: UUID,
    city: str | None,
    cuisine: str | None,
    vegetarian: bool | None,
    minimum_rating: Decimal | None,
    max_delivery_fee: Decimal | None,
    max_delivery_eta: int | None,
    search: str | None,
    dish_search: str | None,
    max_dish_price_exclusive: Decimal | None,
    is_open: bool | None,
    offset: int,
    limit: int,
) -> RestaurantListResponse:
    user, excluded_allergens = _catalog_context(db, user_id)
    query = select(Restaurant)
    if city:
        query = query.where(func.lower(Restaurant.city) == city.strip().lower())
    if cuisine:
        query = query.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if minimum_rating is not None:
        query = query.where(Restaurant.rating >= minimum_rating)
    if max_delivery_fee is not None:
        query = query.where(Restaurant.delivery_fee <= max_delivery_fee)
    if search:
        query = query.where(Restaurant.name.ilike(f"%{search.strip()}%"))
    if is_open is not None:
        query = query.where(Restaurant.is_open.is_(is_open))

    candidates = list(
        db.scalars(
            query.order_by(Restaurant.city, Restaurant.name, Restaurant.id)
        ).all()
    )
    dishes_by_restaurant = _compatible_available_dishes(
        db, candidates, user.diet, excluded_allergens
    )
    centres: dict[str, tuple[float, float]] = {}
    matched: list[Restaurant] = []
    eta_by_restaurant: dict[UUID, int] = {}
    for restaurant in candidates:
        dishes = dishes_by_restaurant.get(restaurant.id, [])
        if vegetarian:
            dishes = [
                dish
                for dish in dishes
                if dish_is_compatible(dish, "veg", excluded_allergens)
            ]
        if dish_search:
            needle = dish_search.strip().casefold()
            dishes = [dish for dish in dishes if needle in dish.name.casefold()]
        if max_dish_price_exclusive is not None:
            dishes = [
                dish
                for dish in dishes
                if dish.price < max_dish_price_exclusive
            ]
        if not dishes:
            continue
        estimated_eta = min(
            _dish_eta_minutes(db, dish, centres) for dish in dishes
        )
        if max_delivery_eta is not None and estimated_eta > max_delivery_eta:
            continue
        matched.append(restaurant)
        eta_by_restaurant[restaurant.id] = estimated_eta
    total = len(matched)
    restaurants = matched[offset : offset + limit]
    return RestaurantListResponse(
        items=_restaurant_responses(db, restaurants, eta_by_restaurant),
        total=total,
        offset=offset,
        limit=limit,
    )


def get_restaurant(db: Session, restaurant_id: UUID | str) -> RestaurantResponse:
    restaurant = _find_restaurant(db, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found.")
    return _restaurant_responses(db, [restaurant])[0]


def list_menu(
    db: Session,
    restaurant_id: UUID | str,
    *,
    user_id: UUID,
    category: str | None,
    vegetarian: bool | None,
    min_price: Decimal | None,
    max_price: Decimal | None,
    search: str | None,
    available: bool | None,
    offset: int,
    limit: int,
    exclude_allergens: list[str] | None = None,
) -> MenuResponse:
    user, saved_restrictions = _catalog_context(db, user_id)
    restaurant = _find_restaurant(db, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found.")
    query = select(Dish).where(Dish.restaurant_id == restaurant.id)
    if category:
        query = query.where(func.lower(Dish.category) == category.strip().lower())
    if vegetarian:
        query = query.where(Dish.veg_type == "veg")
    if min_price is not None:
        query = query.where(Dish.price >= min_price)
    if max_price is not None:
        query = query.where(Dish.price <= max_price)
    if search:
        query = query.where(Dish.name.ilike(f"%{search.strip()}%"))
    query = query.where(Dish.available.is_(True if available is None else available))
    candidates = db.scalars(
        query.order_by(Dish.name).options(selectinload(Dish.restaurant))
    ).all()
    restrictions = normalize_requested_allergens(
        [*saved_restrictions, *(exclude_allergens or [])]
    )
    compatible = [
        dish
        for dish in candidates
        if dish_is_compatible(dish, user.diet, restrictions)
        and (
            not vegetarian
            or dish_is_compatible(dish, "veg", restrictions)
        )
    ]
    total = len(compatible)
    dishes = compatible[offset : offset + limit]
    centres: dict[str, tuple[float, float]] = {}
    return MenuResponse(
        restaurant_id=restaurant.id,
        items=[_dish_response(db, dish, centres) for dish in dishes],
        total=total,
        offset=offset,
        limit=limit,
    )


def get_dish(
    db: Session, dish_id: UUID | str, *, user_id: UUID
) -> DishResponse:
    _catalog_context(db, user_id)
    dish = _find_dish(db, dish_id)
    if dish is None:
        raise HTTPException(status_code=404, detail="Dish not found.")
    return _dish_response(db, dish)


def search_restaurants_with_dishes(
    db: Session,
    *,
    user_id: UUID,
    city: str,
    cuisine: str | None,
    vegetarian: bool | None,
    dish_search: str | None,
    max_price: Decimal | None,
    min_spice: int | None,
    minimum_rating: Decimal | None,
    max_delivery_eta: int | None,
    search: str | None,
    is_open: bool,
    exclude_allergens: list[str] | None,
    offset: int,
    limit: int,
) -> MCPRestaurantSearchResponse:
    user, saved_restrictions = _catalog_context(db, user_id)
    restrictions = normalize_requested_allergens(
        [*saved_restrictions, *(exclude_allergens or [])]
    )
    query = select(Restaurant).where(
        func.lower(Restaurant.city) == city.strip().lower(),
        Restaurant.is_open.is_(is_open),
    )
    if cuisine:
        query = query.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if minimum_rating is not None:
        query = query.where(Restaurant.rating >= minimum_rating)
    if search:
        query = query.where(Restaurant.name.ilike(f"%{search.strip()}%"))
    restaurants = db.scalars(
        query.order_by(Restaurant.name, Restaurant.id).options(
            selectinload(Restaurant.dishes)
        )
    ).all()
    centres: dict[str, tuple[float, float]] = {}
    matches: list[MCPRestaurantHit] = []
    for restaurant in restaurants:
        matched_dishes: list[MCPDishHit] = []
        for dish in restaurant.dishes:
            if not dish.available:
                continue
            if vegetarian and not dish_is_compatible(
                dish, "veg", restrictions
            ):
                continue
            if not dish_is_compatible(
                dish,
                user.diet,
                restrictions,
            ):
                continue
            if dish_search and dish_search.strip().lower() not in dish.name.lower():
                continue
            if max_price is not None and dish.price > max_price:
                continue
            if min_spice is not None and dish.spice_level < min_spice:
                continue
            eta_minutes = _dish_eta_minutes(db, dish, centres)
            if max_delivery_eta is not None and eta_minutes > max_delivery_eta:
                continue
            matched_dishes.append(
                MCPDishHit(
                    dish_id=dish.id,
                    name=dish.name,
                    price=dish.price,
                    spice_level=dish.spice_level,
                    veg_type=dish.veg_type,
                    jain_friendly=dish.jain_friendly,
                    allergens=normalize_allergens(dish.allergens),
                    eta_minutes=eta_minutes,
                )
            )
        if matched_dishes:
            matched_dishes.sort(key=lambda hit: hit.name.lower())
            matches.append(
                MCPRestaurantHit(
                    id=restaurant.id,
                    external_id=restaurant.external_id,
                    name=restaurant.name,
                    city=restaurant.city,
                    cuisine=restaurant.cuisine,
                    rating=restaurant.rating,
                    is_open=restaurant.is_open,
                    price_band=restaurant.price_band,
                    dishes=matched_dishes[:5],
                )
            )
    total = len(matches)
    return MCPRestaurantSearchResponse(
        items=matches[offset : offset + limit],
        total=total,
        offset=offset,
        limit=limit,
    )


def _cart_for_user(db: Session, user_id: UUID, *, create: bool = False) -> Cart | None:
    _require_user(db, user_id)
    cart = db.scalar(
        select(Cart)
        .where(Cart.user_id == user_id)
        .options(selectinload(Cart.items).selectinload(CartItem.dish))
        .with_for_update()
    )
    if cart is None and create:
        cart = Cart(user_id=user_id)
        db.add(cart)
        db.flush()
    return cart


def _cart_response(cart: Cart | None) -> CartResponse:
    if cart is None:
        return CartResponse(
            id=None,
            restaurant_id=None,
            items=[],
            total=Decimal("0.00"),
            delivery_fee=Decimal("0.00"),
            exclude_allergens=[],
            max_total=None,
        )
    items = [
        CartItemResponse(
            id=item.id,
            dish_id=item.dish_id,
            dish_name=item.dish.name,
            quantity=item.quantity,
            unit_price=item.dish.price,
            line_total=item.dish.price * item.quantity,
        )
        for item in cart.items
    ]
    total = sum((item.line_total for item in items), Decimal("0.00"))
    restaurant_id = cart.items[0].dish.restaurant_id if cart.items else None
    return CartResponse(
        id=cart.id,
        restaurant_id=restaurant_id,
        items=items,
        total=total,
        delivery_fee=Decimal("0.00"),
        exclude_allergens=normalize_allergens(cart.exclude_allergens or []),
        max_total=cart.max_total,
    )


def _cart_subtotal(cart: Cart) -> Decimal:
    return sum(
        (item.dish.price * item.quantity for item in cart.items), Decimal("0.00")
    )


def _effective_allergens(user: User, cart: Cart) -> list[str]:
    try:
        return normalize_allergens(
            [*(user.allergens or []), *(cart.exclude_allergens or [])]
        )
    except ValueError:
        raise HTTPException(
            status_code=409, detail="A saved dietary restriction is invalid."
        ) from None


def _conflicting_dish_names(user: User, cart: Cart) -> list[str]:
    restrictions = _effective_allergens(user, cart)
    return [
        item.dish.name
        for item in cart.items
        if not dish_is_compatible(item.dish, user.diet, restrictions)
    ]


def _raise_cart_conflicts(names: list[str]) -> None:
    if names:
        joined = ", ".join(sorted(set(names)))
        raise HTTPException(
            status_code=409,
            detail=f"Cart contains dishes incompatible with the saved dietary restrictions: {joined}.",
        )


def get_cart(db: Session, user_id: UUID) -> CartResponse:
    return _cart_response(_cart_for_user(db, user_id))


def update_cart(
    db: Session,
    user_id: UUID,
    *,
    restaurant_id: UUID | str | None,
    dish_id: UUID | str | None,
    quantity: int,
    mode: str,
    exclude_allergens: list[str] | None = None,
    max_total: Decimal | None = None,
    update_max_total: bool = False,
) -> CartResponse:
    _require_user(db, user_id)
    if mode not in {"add", "set"} or not 0 <= quantity <= 99:
        raise HTTPException(
            status_code=422, detail="Invalid cart update mode or quantity."
        )
    if mode == "add" and quantity == 0:
        raise HTTPException(
            status_code=422, detail="Quantity must be at least 1 when mode is add."
        )
    cart = _cart_for_user(db, user_id, create=True)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")
    if user.unsupported_allergens and (
        quantity > 0 or dish_id is not None or update_max_total
    ):
        raise HTTPException(
            status_code=409,
            detail="Food ordering is blocked by an unsupported allergen restriction.",
        )
    requested_allergens = normalize_requested_allergens(exclude_allergens or [])
    cart.exclude_allergens = normalize_requested_allergens(
        [*(cart.exclude_allergens or []), *requested_allergens]
    )
    if update_max_total:
        cart.max_total = max_total

    restrictions_only = (
        mode == "set"
        and quantity == 0
        and dish_id is None
        and restaurant_id is None
        and bool(requested_allergens)
    )
    if dish_id is None:
        if not restrictions_only:
            raise HTTPException(status_code=422, detail="dish_id is required.")
        cart.version += 1
        conflicts = _conflicting_dish_names(user, cart)
        db.commit()
        _raise_cart_conflicts(conflicts)
        return _cart_response(_cart_for_user(db, user_id))

    dish_uuid = _identifier_uuid(dish_id)
    predicate = (
        Dish.id == dish_uuid
        if dish_uuid is not None
        else Dish.external_id == str(dish_id)
    )
    dish = db.scalar(
        select(Dish)
        .join(Restaurant)
        .where(predicate)
        .options(selectinload(Dish.restaurant))
        .with_for_update()
    )
    if dish is None:
        raise HTTPException(status_code=404, detail="Dish not found.")
    if restaurant_id is not None:
        restaurant = _find_restaurant(db, restaurant_id)
        if restaurant is None:
            raise HTTPException(status_code=404, detail="Restaurant not found.")
        if restaurant.id != dish.restaurant_id:
            raise HTTPException(
                status_code=409,
                detail="Dish does not belong to the requested restaurant.",
            )
    item = next((existing for existing in cart.items if existing.dish_id == dish.id), None)
    if mode == "set" and quantity == 0:
        if item is None:
            raise HTTPException(status_code=404, detail="Cart item not found.")
        cart.items.remove(item)
        cart.version += 1
        db.commit()
        return _cart_response(_cart_for_user(db, user_id))
    if not dish.available or not dish.restaurant.is_open:
        raise HTTPException(status_code=409, detail="Dish or restaurant is unavailable.")
    if not dish_is_compatible(
        dish, user.diet, _effective_allergens(user, cart)
    ):
        cart.version += 1
        db.commit()
        raise HTTPException(
            status_code=409,
            detail=f"Dish {dish.name!r} is incompatible with the saved dietary restrictions.",
        )
    if cart.items and cart.items[0].dish.restaurant_id != dish.restaurant_id:
        raise HTTPException(
            status_code=409, detail="A cart cannot contain multiple restaurants."
        )
    if mode == "set" and item is not None:
        item.quantity = quantity
    elif item is None:
        if quantity == 0:
            raise HTTPException(status_code=422, detail="Quantity must be positive.")
        cart.items.append(CartItem(dish=dish, quantity=quantity))
    elif mode == "add" and item.quantity + quantity > 99:
        raise HTTPException(
            status_code=422, detail="Cart item quantity cannot exceed 99."
        )
    elif mode == "add":
        item.quantity += quantity
    else:
        cart.items.append(CartItem(dish=dish, quantity=quantity))
    cart.version += 1
    _raise_cart_conflicts(_conflicting_dish_names(user, cart))
    if cart.max_total is not None and _cart_subtotal(cart) > cart.max_total:
        raise HTTPException(
            status_code=409,
            detail=f"Cart subtotal exceeds the saved maximum of {cart.max_total}.",
        )
    db.commit()
    return _cart_response(_cart_for_user(db, user_id))


def add_cart_item(
    db: Session, user_id: UUID, dish_id: UUID | str, quantity: int
) -> CartResponse:
    return update_cart(
        db,
        user_id,
        restaurant_id=None,
        dish_id=dish_id,
        quantity=quantity,
        mode="add",
    )


def _owned_cart_item(db: Session, user_id: UUID, item_id: UUID) -> CartItem:
    item = db.scalar(
        select(CartItem)
        .join(Cart)
        .where(CartItem.id == item_id, Cart.user_id == user_id)
        .options(selectinload(CartItem.cart).selectinload(Cart.items).selectinload(CartItem.dish))
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Cart item not found.")
    return item


def update_cart_item(
    db: Session, user_id: UUID, item_id: UUID, quantity: int
) -> CartResponse:
    _require_user(db, user_id)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")
    if user.unsupported_allergens and quantity > 0:
        raise HTTPException(
            status_code=409,
            detail="Food ordering is blocked by an unsupported allergen restriction.",
        )
    item = _owned_cart_item(db, user_id, item_id)
    if quantity == 0:
        item.cart.items.remove(item)
    else:
        item.quantity = quantity
    item.cart.version += 1
    _raise_cart_conflicts(_conflicting_dish_names(user, item.cart))
    if item.cart.max_total is not None and _cart_subtotal(item.cart) > item.cart.max_total:
        raise HTTPException(
            status_code=409,
            detail=f"Cart subtotal exceeds the saved maximum of {item.cart.max_total}.",
        )
    db.commit()
    return _cart_response(_cart_for_user(db, user_id))


def remove_cart_item(db: Session, user_id: UUID, item_id: UUID) -> CartResponse:
    _require_user(db, user_id)
    item = _owned_cart_item(db, user_id, item_id)
    item.cart.version += 1
    item.cart.items.remove(item)
    db.commit()
    return _cart_response(_cart_for_user(db, user_id))


def clear_cart(db: Session, user_id: UUID) -> CartResponse:
    _require_user(db, user_id)
    cart = _cart_for_user(db, user_id)
    if cart is not None:
        for item in list(cart.items):
            cart.items.remove(item)
        cart.exclude_allergens = []
        cart.max_total = None
        cart.version += 1
        db.commit()
    return _cart_response(_cart_for_user(db, user_id))


def derive_order_status(order: Order, now: datetime | None = None) -> str:
    """Derive a non-terminal order status from its age; only cancellation is stored."""
    if order.status == "CANCELLED":
        return "CANCELLED"
    current_time = now or datetime.now(UTC)
    created_at = order.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)
    elapsed_seconds = max(0, (current_time - created_at).total_seconds())
    steps = int(elapsed_seconds // settings.order_step_seconds)
    return ORDER_STEPS[min(steps, len(ORDER_STEPS) - 1)]


def _order_eta(db: Session, restaurant: Restaurant, prep_minutes: int) -> int:
    return math.ceil(prep_minutes + _travel_minutes(db, restaurant))


def _order_response(
    db: Session, order: Order, now: datetime | None = None
) -> OrderResponse:
    max_prep_minutes = max(
        (item.dish.prep_minutes for item in order.items), default=1
    )
    return OrderResponse(
        id=order.id,
        restaurant_id=order.restaurant_id,
        status=derive_order_status(order, now),
        delivery_fee=order.delivery_fee,
        total_amount=order.total_amount,
        delivery_eta_minutes=_order_eta(db, order.restaurant, max_prep_minutes),
        created_at=order.created_at,
        restaurant_name=order.restaurant.name,
        items=[
            OrderItemResponse(
                id=item.id,
                dish_id=item.dish_id,
                dish_name=item.dish_name,
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=item.unit_price * item.quantity,
            )
            for item in order.items
        ],
    )


def _validated_cart(db: Session, user_id: UUID) -> tuple[Cart, Restaurant]:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")
    if user.unsupported_allergens:
        raise HTTPException(
            status_code=409,
            detail="Food ordering is blocked by an unsupported allergen restriction.",
        )
    cart = _cart_for_user(db, user_id)
    if cart is None or not cart.items:
        raise HTTPException(status_code=400, detail="Cart is empty.")
    restaurant = cart.items[0].dish.restaurant
    if not restaurant.is_open:
        raise HTTPException(status_code=409, detail="Restaurant is closed.")
    if any(not item.dish.available for item in cart.items):
        raise HTTPException(status_code=409, detail="A cart dish is unavailable.")
    _raise_cart_conflicts(_conflicting_dish_names(user, cart))
    subtotal = _cart_subtotal(cart)
    if cart.max_total is not None and subtotal > cart.max_total:
        raise HTTPException(
            status_code=409,
            detail=f"Cart subtotal exceeds the saved maximum of {cart.max_total}.",
        )
    return cart, restaurant


def preview_order(db: Session, user_id: UUID) -> OrderPreviewResponse:
    cart, restaurant = _validated_cart(db, user_id)
    user = db.get(User, user_id)
    cart_response = _cart_response(cart)
    subtotal = _cart_subtotal(cart)
    eta = _order_eta(
        db, restaurant, max(item.dish.prep_minutes for item in cart.items)
    )
    return OrderPreviewResponse(
        restaurant_id=restaurant.id,
        subtotal=subtotal,
        delivery_fee=Decimal("0.00"),
        total_amount=subtotal,
        delivery_eta_minutes=eta,
        items=cart_response.items,
        high_value=subtotal > Decimal("2000.00"),
        over_budget=user is not None and subtotal > user.budget,
    )


def _cart_fingerprint(cart: Cart, restaurant: Restaurant, user: User) -> str:
    subtotal = _cart_subtotal(cart)
    state = {
        "cart_id": str(cart.id),
        "version": cart.version,
        "restaurant_id": str(restaurant.id),
        "delivery_fee": "0.00",
        "subtotal": str(subtotal),
        "max_total": str(cart.max_total) if cart.max_total is not None else None,
        "cart_exclude_allergens": normalize_allergens(cart.exclude_allergens or []),
        "profile_diet": user.diet,
        "profile_allergens": normalize_allergens(user.allergens or []),
        "unsupported_allergens": sorted(user.unsupported_allergens or []),
        "items": [
            {
                "dish_id": str(item.dish_id),
                "quantity": item.quantity,
                "price": str(item.dish.price),
                "available": item.dish.available,
            }
            for item in sorted(cart.items, key=lambda row: str(row.dish_id))
        ],
    }
    return hashlib.sha256(
        json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def create_order_preview(db: Session, user_id: UUID) -> OrderPreviewResponse:
    confirmation_id = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + ORDER_PREVIEW_TTL
    with db.begin():
        user = db.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None:
            raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")
        if user.unsupported_allergens:
            raise HTTPException(
                status_code=409,
                detail="Food ordering is blocked by an unsupported allergen restriction.",
            )
        cart, restaurant = _validated_cart(db, user_id)
        fingerprint = _cart_fingerprint(cart, restaurant, user)
        cart_response = _cart_response(cart)
        subtotal = _cart_subtotal(cart)
        eta = _order_eta(
            db, restaurant, max(item.dish.prep_minutes for item in cart.items)
        )
        db.add(
            OrderPreviewConfirmation(
                confirmation_hash=hashlib.sha256(confirmation_id.encode("utf-8")).hexdigest(),
                user_id=user_id,
                cart_id=cart.id,
                cart_version=cart.version,
                cart_fingerprint=fingerprint,
                expires_at=expires_at,
            )
        )
        preview = OrderPreviewResponse(
            confirmation_id=confirmation_id,
            expires_at=expires_at,
            restaurant_id=restaurant.id,
            subtotal=subtotal,
            delivery_fee=Decimal("0.00"),
            total_amount=subtotal,
            delivery_eta_minutes=eta,
            items=cart_response.items,
            high_value=subtotal > Decimal("2000.00"),
            over_budget=subtotal > user.budget,
        )
    return preview


def create_order(
    db: Session, user_id: UUID, request: PlaceOrderRequest
) -> OrderResponse:
    confirmation_hash = hashlib.sha256(request.confirmation_id.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)
    order_id: UUID
    with db.begin():
        user = db.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None:
            raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")
        if user.unsupported_allergens:
            raise HTTPException(
                status_code=409,
                detail="Food ordering is blocked by an unsupported allergen restriction.",
            )
        confirmation = db.scalar(
            select(OrderPreviewConfirmation)
            .where(OrderPreviewConfirmation.confirmation_hash == confirmation_hash)
            .with_for_update()
        )
        if confirmation is None:
            raise HTTPException(status_code=409, detail="Order confirmation is invalid.")
        if confirmation.user_id != user_id:
            raise HTTPException(status_code=404, detail="Order confirmation not found.")
        if confirmation.used_at is not None:
            raise HTTPException(status_code=409, detail="Order confirmation has already been used.")
        if confirmation.expires_at <= now:
            raise HTTPException(status_code=409, detail="Order confirmation has expired.")

        cart, restaurant = _validated_cart(db, user_id)
        if (
            cart.id != confirmation.cart_id
            or cart.version != confirmation.cart_version
            or _cart_fingerprint(cart, restaurant, user)
            != confirmation.cart_fingerprint
        ):
            raise HTTPException(
                status_code=409,
                detail="Cart changed after preview; generate a new order confirmation.",
            )

        subtotal = _cart_subtotal(cart)
        if (
            subtotal > Decimal("2000.00")
            and confirmation.high_value_acknowledged_at is None
        ):
            raise HTTPException(
                status_code=409,
                detail="This order exceeds ₹2,000 and requires explicit high-value acknowledgement.",
            )
        order = Order(
            user_id=user_id,
            restaurant_id=restaurant.id,
            status="PLACED",
            delivery_fee=Decimal("0.00"),
            total_amount=subtotal,
        )
        db.add(order)
        db.flush()
        for cart_item in list(cart.items):
            db.add(
                OrderItem(
                    order_id=order.id,
                    dish_id=cart_item.dish_id,
                    dish_name=cart_item.dish.name,
                    quantity=cart_item.quantity,
                    unit_price=cart_item.dish.price,
                )
            )
            db.delete(cart_item)
        cart.exclude_allergens = []
        cart.max_total = None
        cart.version += 1
        confirmation.used_at = now
        order_id = order.id

    persisted_order = db.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == user_id)
        .options(
            selectinload(Order.items).selectinload(OrderItem.dish),
            selectinload(Order.restaurant),
        )
    )
    if persisted_order is None:
        raise RuntimeError("Committed order could not be reloaded.")
    return _order_response(db, persisted_order)


def acknowledge_high_value_order(
    db: Session, user_id: UUID, confirmation_id: str
) -> HighValueOrderAcknowledgementResponse:
    confirmation_hash = hashlib.sha256(confirmation_id.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)
    with db.begin():
        user = db.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None:
            raise HTTPException(status_code=401, detail="Authenticated user no longer exists.")
        if user.unsupported_allergens:
            raise HTTPException(
                status_code=409,
                detail="Food ordering is blocked by an unsupported allergen restriction.",
            )
        confirmation = db.scalar(
            select(OrderPreviewConfirmation)
            .where(OrderPreviewConfirmation.confirmation_hash == confirmation_hash)
            .with_for_update()
        )
        if confirmation is None:
            raise HTTPException(status_code=409, detail="Order confirmation is invalid.")
        if confirmation.user_id != user_id:
            raise HTTPException(status_code=404, detail="Order confirmation not found.")
        if confirmation.used_at is not None:
            raise HTTPException(status_code=409, detail="Order confirmation has already been used.")
        if confirmation.expires_at <= now:
            raise HTTPException(status_code=409, detail="Order confirmation has expired.")

        cart, restaurant = _validated_cart(db, user_id)
        if (
            cart.id != confirmation.cart_id
            or cart.version != confirmation.cart_version
            or _cart_fingerprint(cart, restaurant, user)
            != confirmation.cart_fingerprint
        ):
            raise HTTPException(
                status_code=409,
                detail="Cart changed after preview; generate a new order confirmation.",
            )
        if _cart_subtotal(cart) <= Decimal("2000.00"):
            raise HTTPException(
                status_code=409,
                detail="High-value acknowledgement is only required above ₹2,000.",
            )
        if confirmation.high_value_acknowledged_at is None:
            confirmation.high_value_acknowledged_at = now
    return HighValueOrderAcknowledgementResponse(acknowledged=True)


def list_orders(
    db: Session,
    user_id: UUID,
    *,
    offset: int,
    limit: int,
    now: datetime | None = None,
) -> OrderListResponse:
    _require_user(db, user_id)
    query = select(Order).where(Order.user_id == user_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    orders = db.scalars(
        query.options(selectinload(Order.items).selectinload(OrderItem.dish))
        .options(selectinload(Order.restaurant))
        .order_by(Order.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return OrderListResponse(
        items=[_order_response(db, order, now) for order in orders],
        total=total,
        offset=offset,
        limit=limit,
    )


def get_order(
    db: Session, user_id: UUID, order_id: UUID, now: datetime | None = None
) -> OrderResponse:
    _require_user(db, user_id)
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user_id)
        .options(
            selectinload(Order.items).selectinload(OrderItem.dish),
            selectinload(Order.restaurant),
        )
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found.")
    return _order_response(db, order, now)


def cancel_order(
    db: Session, user_id: UUID, order_id: UUID, now: datetime | None = None
) -> OrderResponse:
    _require_user(db, user_id)
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user_id)
        .options(
            selectinload(Order.items).selectinload(OrderItem.dish),
            selectinload(Order.restaurant),
        )
        .with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found.")
    if derive_order_status(order, now) not in {"PLACED", "ACCEPTED"}:
        raise HTTPException(status_code=409, detail="Order can no longer be cancelled.")
    order.status = "CANCELLED"
    db.commit()
    return _order_response(db, order, now)
