import math
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.models import Cart, CartItem, Dish, Order, OrderItem, Restaurant, User
from app.schemas.commerce import (
    CartItemResponse,
    CartResponse,
    DishResponse,
    MenuResponse,
    OrderItemResponse,
    OrderListResponse,
    OrderPreviewResponse,
    OrderResponse,
    RestaurantListResponse,
    RestaurantResponse,
)


ESTIMATED_DELIVERY_DISTANCE_KM = 3
ESTIMATED_TRAVEL_SPEED_KMH = 20
TRAVEL_MINUTES = math.ceil(ESTIMATED_DELIVERY_DISTANCE_KM / ESTIMATED_TRAVEL_SPEED_KMH * 60)
DEFAULT_PREP_MINUTES = 15
ORDER_TRANSITIONS = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "PREPARING",
    "PREPARING": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}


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


def _restaurant_eta_expression():
    average_prep = (
        select(func.avg(Dish.prep_minutes))
        .where(Dish.restaurant_id == Restaurant.id, Dish.available.is_(True))
        .correlate(Restaurant)
        .scalar_subquery()
    )
    return func.ceil(func.coalesce(average_prep, DEFAULT_PREP_MINUTES)) + TRAVEL_MINUTES


def _restaurant_responses(db: Session, restaurants: list[Restaurant]) -> list[RestaurantResponse]:
    if not restaurants:
        return []
    restaurant_ids = [restaurant.id for restaurant in restaurants]
    averages = db.execute(
        select(Dish.restaurant_id, func.avg(Dish.prep_minutes))
        .where(Dish.restaurant_id.in_(restaurant_ids), Dish.available.is_(True))
        .group_by(Dish.restaurant_id)
    ).all()
    average_by_id = {restaurant_id: avg for restaurant_id, avg in averages}
    responses = []
    for restaurant in restaurants:
        average = average_by_id.get(restaurant.id)
        prep_minutes = math.ceil(float(average)) if average is not None else DEFAULT_PREP_MINUTES
        values = {
            column.name: getattr(restaurant, column.name)
            for column in Restaurant.__table__.columns
        }
        values["estimated_delivery_minutes"] = prep_minutes + TRAVEL_MINUTES
        responses.append(RestaurantResponse.model_validate(values))
    return responses


def list_restaurants(
    db: Session,
    *,
    city: str | None,
    cuisine: str | None,
    vegetarian: bool | None,
    minimum_rating: Decimal | None,
    max_delivery_fee: Decimal | None,
    max_delivery_eta: int | None,
    search: str | None,
    is_open: bool | None,
    offset: int,
    limit: int,
) -> RestaurantListResponse:
    query = select(Restaurant)
    if city:
        query = query.where(func.lower(Restaurant.city) == city.strip().lower())
    if cuisine:
        query = query.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if vegetarian:
        query = query.where(
            select(Dish.id)
            .where(
                Dish.restaurant_id == Restaurant.id,
                Dish.veg_type == "veg",
                Dish.available.is_(True),
            )
            .exists()
        )
    if minimum_rating is not None:
        query = query.where(Restaurant.rating >= minimum_rating)
    if max_delivery_fee is not None:
        query = query.where(Restaurant.delivery_fee <= max_delivery_fee)
    if max_delivery_eta is not None:
        query = query.where(_restaurant_eta_expression() <= max_delivery_eta)
    if search:
        query = query.where(Restaurant.name.ilike(f"%{search.strip()}%"))
    if is_open is not None:
        query = query.where(Restaurant.is_open.is_(is_open))

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    restaurants = list(
        db.scalars(
            query.order_by(Restaurant.city, Restaurant.name).offset(offset).limit(limit)
        ).all()
    )
    return RestaurantListResponse(
        items=_restaurant_responses(db, restaurants),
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
    category: str | None,
    vegetarian: bool | None,
    min_price: Decimal | None,
    max_price: Decimal | None,
    search: str | None,
    available: bool | None,
    offset: int,
    limit: int,
) -> MenuResponse:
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
    if available is not None:
        query = query.where(Dish.available.is_(available))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    dishes = db.scalars(query.order_by(Dish.name).offset(offset).limit(limit)).all()
    return MenuResponse(
        restaurant_id=restaurant.id,
        items=[DishResponse.model_validate(dish) for dish in dishes],
        total=total,
        offset=offset,
        limit=limit,
    )


def get_dish(db: Session, dish_id: UUID | str) -> DishResponse:
    dish = _find_dish(db, dish_id)
    if dish is None:
        raise HTTPException(status_code=404, detail="Dish not found.")
    return DishResponse.model_validate(dish)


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
        return CartResponse(id=None, restaurant_id=None, items=[], total=Decimal("0.00"))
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
    return CartResponse(id=cart.id, restaurant_id=restaurant_id, items=items, total=total)


def get_cart(db: Session, user_id: UUID) -> CartResponse:
    return _cart_response(_cart_for_user(db, user_id))


def add_cart_item(
    db: Session, user_id: UUID, dish_id: UUID | str, quantity: int
) -> CartResponse:
    _require_user(db, user_id)
    dish_uuid = _identifier_uuid(dish_id)
    predicate = Dish.id == dish_uuid if dish_uuid is not None else Dish.external_id == str(dish_id)
    dish = db.scalar(
        select(Dish).join(Restaurant).where(predicate).with_for_update()
    )
    if dish is None:
        raise HTTPException(status_code=404, detail="Dish not found.")
    if not dish.available or not dish.restaurant.is_open:
        raise HTTPException(status_code=409, detail="Dish or restaurant is unavailable.")
    cart = _cart_for_user(db, user_id, create=True)
    if cart.items and cart.items[0].dish.restaurant_id != dish.restaurant_id:
        raise HTTPException(status_code=409, detail="A cart cannot contain multiple restaurants.")
    item = next((existing for existing in cart.items if existing.dish_id == dish.id), None)
    if item is None:
        cart.items.append(CartItem(dish_id=dish.id, quantity=quantity))
    elif item.quantity + quantity > 99:
        raise HTTPException(status_code=422, detail="Cart item quantity cannot exceed 99.")
    else:
        item.quantity += quantity
    db.commit()
    cart = _cart_for_user(db, user_id)
    return _cart_response(cart)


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
    item = _owned_cart_item(db, user_id, item_id)
    item.quantity = quantity
    db.commit()
    return _cart_response(_cart_for_user(db, user_id))


def remove_cart_item(db: Session, user_id: UUID, item_id: UUID) -> CartResponse:
    _require_user(db, user_id)
    item = _owned_cart_item(db, user_id, item_id)
    item.cart.items.remove(item)
    db.commit()
    return _cart_response(_cart_for_user(db, user_id))


def clear_cart(db: Session, user_id: UUID) -> CartResponse:
    _require_user(db, user_id)
    cart = _cart_for_user(db, user_id)
    if cart is not None:
        for item in list(cart.items):
            cart.items.remove(item)
        db.commit()
    return _cart_response(_cart_for_user(db, user_id))


def _order_response(order: Order) -> OrderResponse:
    eta = max((item.dish.prep_minutes for item in order.items), default=DEFAULT_PREP_MINUTES)
    return OrderResponse(
        id=order.id,
        restaurant_id=order.restaurant_id,
        status=order.status,
        total_amount=order.total_amount,
        delivery_eta_minutes=eta + TRAVEL_MINUTES,
        created_at=order.created_at,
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
    _require_user(db, user_id)
    cart = _cart_for_user(db, user_id)
    if cart is None or not cart.items:
        raise HTTPException(status_code=400, detail="Cart is empty.")
    restaurant = cart.items[0].dish.restaurant
    if not restaurant.is_open:
        raise HTTPException(status_code=409, detail="Restaurant is closed.")
    if any(not item.dish.available for item in cart.items):
        raise HTTPException(status_code=409, detail="A cart dish is unavailable.")
    return cart, restaurant


def preview_order(db: Session, user_id: UUID) -> OrderPreviewResponse:
    cart, restaurant = _validated_cart(db, user_id)
    cart_response = _cart_response(cart)
    eta = max(
        (item.dish.prep_minutes for item in cart.items),
        default=DEFAULT_PREP_MINUTES,
    )
    return OrderPreviewResponse(
        restaurant_id=restaurant.id,
        total_amount=cart_response.total,
        delivery_eta_minutes=eta + TRAVEL_MINUTES,
        items=cart_response.items,
    )


def create_order(db: Session, user_id: UUID) -> OrderResponse:
    cart, restaurant = _validated_cart(db, user_id)
    order = Order(
        user_id=user_id,
        restaurant_id=restaurant.id,
        status="PLACED",
        total_amount=sum(
            (item.dish.price * item.quantity for item in cart.items), Decimal("0.00")
        ),
    )
    try:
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
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    persisted_order = db.scalar(
        select(Order)
        .where(Order.id == order.id, Order.user_id == user_id)
        .options(selectinload(Order.items).selectinload(OrderItem.dish))
    )
    if persisted_order is None:
        raise RuntimeError("Committed order could not be reloaded.")
    return _order_response(persisted_order)


def list_orders(
    db: Session, user_id: UUID, *, offset: int, limit: int
) -> OrderListResponse:
    _require_user(db, user_id)
    query = select(Order).where(Order.user_id == user_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    orders = db.scalars(
        query.options(selectinload(Order.items).selectinload(OrderItem.dish))
        .order_by(Order.created_at.desc())
        .offset(offset)
        .limit(limit)
    ).all()
    return OrderListResponse(
        items=[_order_response(order) for order in orders],
        total=total,
        offset=offset,
        limit=limit,
    )


def get_order(db: Session, user_id: UUID, order_id: UUID) -> OrderResponse:
    _require_user(db, user_id)
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user_id)
        .options(selectinload(Order.items).selectinload(OrderItem.dish))
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found.")
    return _order_response(order)


def cancel_order(db: Session, user_id: UUID, order_id: UUID) -> OrderResponse:
    _require_user(db, user_id)
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user_id)
        .options(selectinload(Order.items).selectinload(OrderItem.dish))
        .with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found.")
    if order.status not in {"PLACED", "ACCEPTED"}:
        raise HTTPException(status_code=409, detail="Order can no longer be cancelled.")
    order.status = "CANCELLED"
    db.commit()
    return _order_response(order)


def advance_order_status(db: Session, order_id: UUID) -> Order:
    """Advance one development order by exactly one valid lifecycle transition."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found.")
    next_status = ORDER_TRANSITIONS.get(order.status)
    if next_status is None:
        raise HTTPException(status_code=409, detail="Order has no further status transition.")
    order.status = next_status
    db.commit()
    return order
