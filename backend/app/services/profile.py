import re
from collections.abc import Iterable
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Restaurant

CANONICAL_ALLERGENS = frozenset(
    {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
)
_ALLERGEN_ALIASES = {
    "peanuts": ("peanut",),
    "groundnut": ("peanut",),
    "groundnuts": ("peanut",),
    "nuts": ("peanut", "tree_nut"),
    "tree nuts": ("tree_nut",),
    "tree nut": ("tree_nut",),
    "tree-nut": ("tree_nut",),
    "tree-nuts": ("tree_nut",),
    "milk": ("dairy",),
    "lactose": ("dairy",),
    "wheat": ("gluten",),
    "soya": ("soy",),
    "eggs": ("egg",),
    "prawn": ("shellfish",),
    "prawns": ("shellfish",),
    "shrimp": ("shellfish",),
    "shrimps": ("shellfish",),
}


def normalize_allergens(allergens: Iterable[str] | None) -> list[str]:
    """Normalize supported allergen names and expand aliases deterministically."""
    if allergens is None:
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for value in allergens:
        if not isinstance(value, str):
            raise ValueError("Allergens must be strings.")
        name = re.sub(r"\s+", " ", value.strip().lower())
        if not name:
            raise ValueError("Allergens must not contain blank values.")
        canonical = _ALLERGEN_ALIASES.get(name, (name,))
        unsupported = [item for item in canonical if item not in CANONICAL_ALLERGENS]
        if unsupported:
            supported = ", ".join(sorted(CANONICAL_ALLERGENS))
            raise ValueError(
                f"Unsupported allergen {value.strip()!r}. Supported allergens: {supported}."
            )
        for item in canonical:
            if item not in seen:
                seen.add(item)
                normalized.append(item)
    return normalized


def normalize_requested_allergens(allergens: Iterable[str] | None) -> list[str]:
    try:
        return normalize_allergens(allergens)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from None


def dish_is_compatible(
    dish: Any, diet: str, excluded_allergens: Iterable[str] = ()
) -> bool:
    """Fail closed for incomplete catalog data and enforce profile restrictions."""
    veg_type = getattr(dish, "veg_type", None)
    allergens = getattr(dish, "allergens", None)
    jain_friendly = getattr(dish, "jain_friendly", None)
    if (
        diet not in {"veg", "jain", "eggetarian", "nonveg"}
        or veg_type not in {"veg", "egg", "nonveg"}
        or not isinstance(allergens, (list, tuple, set))
        or not isinstance(jain_friendly, bool)
        or any(not isinstance(value, str) for value in allergens)
    ):
        return False

    try:
        dish_allergens = set(normalize_allergens(allergens))
        restrictions = set(normalize_allergens(excluded_allergens))
    except ValueError:
        return False
    if restrictions.intersection(dish_allergens):
        return False
    if diet == "veg" and (veg_type != "veg" or "egg" in dish_allergens):
        return False
    if diet == "jain" and (
        veg_type != "veg" or not jain_friendly or "egg" in dish_allergens
    ):
        return False
    if diet == "eggetarian" and veg_type not in {"veg", "egg"}:
        return False
    return True


def require_dataset_city(db: Session, city: str) -> str:
    normalized = city.strip()
    exists = db.scalar(
        select(Restaurant.id)
        .where(func.lower(Restaurant.city) == normalized.lower())
        .limit(1)
    )
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown city {normalized!r}; choose a city present in the restaurant dataset.",
        )
    return normalized
