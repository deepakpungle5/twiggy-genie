from decimal import Decimal
import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.profile import normalize_allergens


Diet = Literal["veg", "jain", "eggetarian", "nonveg"]


class EvaluationTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diet: Diet
    allergens: list[str] = Field(default_factory=list, max_length=100)
    city: str = Field(min_length=1, max_length=120)
    budget: Decimal = Field(gt=0, max_digits=10, decimal_places=2)

    @field_validator("city")
    @classmethod
    def normalize_city(cls, city: str) -> str:
        normalized = city.strip()
        if not normalized:
            raise ValueError("city must not be blank")
        return normalized

    @field_validator("allergens")
    @classmethod
    def normalize_allergens(cls, allergens: list[str]) -> list[str]:
        return normalize_allergens(allergens)


class SignupRequest(EvaluationTokenRequest):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=100)
    address: str | None = Field(default=None, max_length=200)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        pattern = re.compile(
            r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
            r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
            r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
        )
        if len(normalized) > 254 or not pattern.fullmatch(normalized):
            raise ValueError("Enter a valid email address.")
        if len(normalized.split("@", 1)[0]) > 64:
            raise ValueError("Email local part must not exceed 64 characters.")
        return normalized

    @field_validator("address")
    @classmethod
    def normalize_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=100)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return SignupRequest.normalize_email(value)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class EvaluationTokenResponse(TokenResponse):
    token: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    diet: Diet
    allergens: list[str]
    city: str
    budget: Decimal
    email: str | None
    address: str | None


class ChatAllergenSafetyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unsupported_allergens: list[str] = Field(default_factory=list, max_length=32)

    @field_validator("unsupported_allergens")
    @classmethod
    def normalize_unsupported_allergens(cls, values: list[str]) -> list[str]:
        normalized: set[str] = set()
        for value in values:
            item = value.strip().casefold()
            if (
                not item
                or len(item) > 80
                or not re.fullmatch(r"[a-z0-9][a-z0-9 _-]*", item)
            ):
                raise ValueError("Unsupported allergen names must be plain text.")
            normalized.add(item)
        return sorted(normalized)


class ChatAllergenSafetyResponse(BaseModel):
    unsupported_allergens: list[str]
    blocked: bool
