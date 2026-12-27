from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_authenticated_user_id
from app.schemas.commerce import (
    CartItemRequest,
    CartItemUpdate,
    CartResponse,
    DishResponse,
    HighValueOrderAcknowledgementRequest,
    HighValueOrderAcknowledgementResponse,
    MenuResponse,
    OrderListResponse,
    OrderPreviewResponse,
    OrderResponse,
    PlaceOrderRequest,
    RestaurantListResponse,
    RestaurantResponse,
)
from app.services import commerce


router = APIRouter(tags=["commerce"])
DbSession = Annotated[Session, Depends(get_db)]
CurrentUserId = Annotated[UUID, Depends(get_authenticated_user_id)]


@router.get("/api/restaurants", response_model=RestaurantListResponse)
def read_restaurants(
    db: DbSession,
    user_id: CurrentUserId,
    city: str | None = None,
    cuisine: str | None = None,
    vegetarian: bool | None = None,
    minimum_rating: Annotated[Decimal | None, Query(ge=0, le=5)] = None,
    max_delivery_fee: Annotated[Decimal | None, Query(ge=0)] = None,
    max_delivery_eta: Annotated[int | None, Query(ge=1)] = None,
    search: str | None = None,
    dish_search: str | None = None,
    max_dish_price_exclusive: Annotated[Decimal | None, Query(gt=0)] = None,
    is_open: bool | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RestaurantListResponse:
    return commerce.list_restaurants(
        db,
        user_id=user_id,
        city=city,
        cuisine=cuisine,
        vegetarian=vegetarian,
        minimum_rating=minimum_rating,
        max_delivery_fee=max_delivery_fee,
        max_delivery_eta=max_delivery_eta,
        search=search,
        dish_search=dish_search,
        max_dish_price_exclusive=max_dish_price_exclusive,
        is_open=is_open,
        offset=offset,
        limit=limit,
    )


@router.get("/api/restaurants/{restaurant_id}", response_model=RestaurantResponse)
def read_restaurant(restaurant_id: str, db: DbSession) -> RestaurantResponse:
    return commerce.get_restaurant(db, restaurant_id)


@router.get(
    "/api/restaurants/{restaurant_id}/menu",
    response_model=MenuResponse,
)
def read_menu(
    restaurant_id: str,
    db: DbSession,
    user_id: CurrentUserId,
    category: str | None = None,
    vegetarian: bool | None = None,
    min_price: Annotated[Decimal | None, Query(ge=0)] = None,
    max_price: Annotated[Decimal | None, Query(ge=0)] = None,
    search: str | None = None,
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
    available: Annotated[
        bool | None,
        Query(
            description=(
                "Defaults to available dishes only. Set false to explicitly include "
                "unavailable dishes."
            )
        ),
    ] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> MenuResponse:
    return commerce.list_menu(
        db,
        restaurant_id,
        user_id=user_id,
        category=category,
        vegetarian=vegetarian,
        min_price=min_price,
        max_price=max_price,
        search=search,
        available=available,
        offset=offset,
        limit=limit,
        exclude_allergens=exclude_allergens,
    )


@router.get("/api/dishes/{dish_id}", response_model=DishResponse)
def read_dish(
    dish_id: str, db: DbSession, user_id: CurrentUserId
) -> DishResponse:
    return commerce.get_dish(db, dish_id, user_id=user_id)


@router.get("/api/cart", response_model=CartResponse)
def read_cart(user_id: CurrentUserId, db: DbSession) -> CartResponse:
    return commerce.get_cart(db, user_id)


@router.post("/api/cart/items", response_model=CartResponse, status_code=status.HTTP_200_OK)
def add_item_to_cart(
    request: CartItemRequest, user_id: CurrentUserId, db: DbSession
) -> CartResponse:
    return commerce.update_cart(
        db,
        user_id,
        restaurant_id=request.restaurant_id,
        dish_id=request.dish_id,
        quantity=request.quantity,
        mode=request.mode,
        exclude_allergens=request.exclude_allergens,
        max_total=request.max_total,
        update_max_total="max_total" in request.model_fields_set,
    )


@router.patch("/api/cart/items/{item_id}", response_model=CartResponse)
def change_cart_item(
    item_id: UUID,
    request: CartItemUpdate,
    user_id: CurrentUserId,
    db: DbSession,
) -> CartResponse:
    return commerce.update_cart_item(db, user_id, item_id, request.quantity)


@router.delete("/api/cart/items/{item_id}", response_model=CartResponse)
def delete_cart_item(
    item_id: UUID, user_id: CurrentUserId, db: DbSession
) -> CartResponse:
    return commerce.remove_cart_item(db, user_id, item_id)


@router.delete("/api/cart", response_model=CartResponse)
def delete_cart(user_id: CurrentUserId, db: DbSession) -> CartResponse:
    return commerce.clear_cart(db, user_id)


@router.get("/api/orders", response_model=OrderListResponse)
def read_orders(
    user_id: CurrentUserId,
    db: DbSession,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> OrderListResponse:
    return commerce.list_orders(db, user_id, offset=offset, limit=limit)


@router.get("/api/orders/preview", response_model=OrderPreviewResponse)
def preview_order(user_id: CurrentUserId, db: DbSession) -> OrderPreviewResponse:
    return commerce.preview_order(db, user_id)


@router.post("/api/orders/preview", response_model=OrderPreviewResponse)
def create_order_preview(
    user_id: CurrentUserId, db: DbSession
) -> OrderPreviewResponse:
    return commerce.create_order_preview(db, user_id)


@router.get("/api/orders/{order_id}", response_model=OrderResponse)
def read_order(
    order_id: UUID, user_id: CurrentUserId, db: DbSession
) -> OrderResponse:
    return commerce.get_order(db, user_id, order_id)


@router.post("/api/orders", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
def place_order(
    request: PlaceOrderRequest, user_id: CurrentUserId, db: DbSession
) -> OrderResponse:
    return commerce.create_order(db, user_id, request)


@router.post(
    "/api/orders/acknowledge-high-value",
    response_model=HighValueOrderAcknowledgementResponse,
)
def acknowledge_high_value_order(
    request: HighValueOrderAcknowledgementRequest,
    user_id: CurrentUserId,
    db: DbSession,
) -> HighValueOrderAcknowledgementResponse:
    return commerce.acknowledge_high_value_order(
        db, user_id, request.confirmation_id
    )


@router.post("/api/orders/{order_id}/cancel", response_model=OrderResponse)
def cancel_order(
    order_id: UUID, user_id: CurrentUserId, db: DbSession
) -> OrderResponse:
    return commerce.cancel_order(db, user_id, order_id)
