from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


OrderStatus = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]


class RestaurantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    external_id: str | None
    name: str
    city: str
    cuisine: str | None
    description: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    rating: Decimal | None
    open_hours: str | None
    is_open: bool
    price_band: int | None
    delivery_fee: Decimal
    estimated_delivery_minutes: int


class RestaurantListResponse(BaseModel):
    items: list[RestaurantResponse]
    total: int
    offset: int
    limit: int


class DishResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    external_id: str | None
    restaurant_id: UUID
    name: str
    category: str | None
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: Decimal
    prep_minutes: int
    rating: Decimal | None
    available: bool


class MenuResponse(BaseModel):
    restaurant_id: UUID
    items: list[DishResponse]
    total: int
    offset: int
    limit: int


class CartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=36)
    quantity: int = Field(default=1, ge=1, le=99)

    @field_validator("dish_id")
    @classmethod
    def validate_dish_identifier(cls, value: str) -> str:
        if len(value) <= 20 and all(character.isalnum() or character in "-_" for character in value):
            return value
        try:
            UUID(value)
        except ValueError:
            raise ValueError("dish_id must be a UUID or dataset external ID") from None
        return value


class CartItemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=1, le=99)


class CartItemResponse(BaseModel):
    id: UUID
    dish_id: UUID
    dish_name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class CartResponse(BaseModel):
    id: UUID | None
    restaurant_id: UUID | None
    items: list[CartItemResponse]
    total: Decimal


class OrderItemResponse(BaseModel):
    id: UUID
    dish_id: UUID
    dish_name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class OrderResponse(BaseModel):
    id: UUID
    restaurant_id: UUID
    status: OrderStatus
    delivery_fee: Decimal
    total_amount: Decimal
    delivery_eta_minutes: int
    created_at: datetime
    items: list[OrderItemResponse]


class OrderPreviewResponse(BaseModel):
    confirmation_id: str | None = None
    expires_at: datetime | None = None
    restaurant_id: UUID
    subtotal: Decimal
    delivery_fee: Decimal
    total_amount: Decimal
    delivery_eta_minutes: int
    items: list[CartItemResponse]


class OrderListResponse(BaseModel):
    items: list[OrderResponse]
    total: int
    offset: int
    limit: int


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=32, max_length=128)


class MCPOrderPreviewResponse(BaseModel):
    confirmation_id: str
    expires_at: datetime
    restaurant_id: UUID
    subtotal: Decimal
    delivery_fee: Decimal
    total_amount: Decimal
    delivery_eta_minutes: int
    items: list[CartItemResponse]


class MCPCartResponse(BaseModel):
    cart_id: UUID | None
    restaurant_id: UUID | None
    items: list[CartItemResponse]
    subtotal: Decimal
    delivery_fee: Decimal
    total: Decimal
