from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.profile import normalize_allergens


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
    latitude: Decimal | None
    longitude: Decimal | None
    rating: Decimal | None
    open_hours: str | None
    is_open: bool
    price_band: int | None
    delivery_fee: Decimal
    estimated_delivery_minutes: int | None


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
    eta_minutes: int


class MenuResponse(BaseModel):
    restaurant_id: UUID
    items: list[DishResponse]
    total: int
    offset: int
    limit: int


class CartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restaurant_id: str | None = Field(default=None, min_length=1, max_length=36)
    dish_id: str | None = Field(default=None, min_length=1, max_length=36)
    quantity: int = Field(default=1, ge=0, le=99)
    mode: Literal["add", "set"] = "add"
    exclude_allergens: list[str] | None = Field(default=None, max_length=100)
    max_total: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)

    @field_validator("restaurant_id", "dish_id")
    @classmethod
    def validate_identifier(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if len(value) <= 20 and all(character.isalnum() or character in "-_" for character in value):
            return value
        try:
            UUID(value)
        except ValueError:
            raise ValueError("identifier must be a UUID or dataset external ID") from None
        return value

    @field_validator("exclude_allergens")
    @classmethod
    def normalize_excluded_allergens(
        cls, value: list[str] | None
    ) -> list[str] | None:
        return normalize_allergens(value) if value is not None else None

    @model_validator(mode="after")
    def validate_operation(self) -> "CartItemRequest":
        if self.restaurant_id is None and self.dish_id is None:
            if (
                self.mode != "set"
                or self.quantity != 0
                or not self.exclude_allergens
            ):
                raise ValueError(
                    "restaurant_id and dish_id are required except for a restrictions-only update."
                )
        elif self.dish_id is None:
            raise ValueError("dish_id is required.")
        if self.mode == "add" and self.quantity == 0:
            raise ValueError("quantity must be at least 1 when mode is add.")
        return self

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
    delivery_fee: Decimal = Decimal("0.00")
    exclude_allergens: list[str] = Field(default_factory=list)
    max_total: Decimal | None = None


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
    restaurant_name: str


class OrderPreviewResponse(BaseModel):
    confirmation_id: str | None = None
    expires_at: datetime | None = None
    restaurant_id: UUID
    subtotal: Decimal
    delivery_fee: Decimal
    total_amount: Decimal
    delivery_eta_minutes: int
    items: list[CartItemResponse]
    high_value: bool
    over_budget: bool


class OrderListResponse(BaseModel):
    items: list[OrderResponse]
    total: int
    offset: int
    limit: int


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=32, max_length=128)


class HighValueOrderAcknowledgementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=32, max_length=128)


class HighValueOrderAcknowledgementResponse(BaseModel):
    acknowledged: bool


class MCPDishHit(BaseModel):
    dish_id: UUID
    name: str
    price: Decimal
    spice_level: int
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    allergens: list[str]
    eta_minutes: int


class MCPRestaurantHit(BaseModel):
    id: UUID
    external_id: str | None
    name: str
    city: str
    cuisine: str | None
    rating: Decimal | None
    is_open: bool
    price_band: int | None
    dishes: list[MCPDishHit]


class MCPRestaurantSearchResponse(BaseModel):
    items: list[MCPRestaurantHit]
    total: int
    offset: int
    limit: int


class MCPOrderPreviewResponse(BaseModel):
    confirmation_id: str
    expires_at: datetime
    restaurant_id: UUID
    subtotal: Decimal
    delivery_fee: Decimal
    total_amount: Decimal
    delivery_eta_minutes: int
    items: list[CartItemResponse]
    high_value: bool
    over_budget: bool


class MCPCartResponse(BaseModel):
    cart_id: UUID | None
    restaurant_id: UUID | None
    items: list[CartItemResponse]
    subtotal: Decimal
    delivery_fee: Decimal
    total: Decimal
    exclude_allergens: list[str]
    max_total: Decimal | None
