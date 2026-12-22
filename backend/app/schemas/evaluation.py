from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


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
        normalized = [allergen.strip() for allergen in allergens]
        if any(not allergen for allergen in normalized):
            raise ValueError("allergens must not contain blank values")
        return normalized


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    diet: Diet
    allergens: list[str]
    city: str
    budget: Decimal
