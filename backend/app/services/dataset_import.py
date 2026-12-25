import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Dish, Restaurant
from app.services.profile import normalize_allergens


DatasetRows = tuple[list[dict], list[dict]]


DEFAULT_DATASET_DIR = (
    Path(__file__).resolve().parents[3]
    / "1797832421911-twiggy_genie_v1"
    / "twiggy_genie_v1"
)
RESTAURANT_COLUMNS = {
    "id",
    "name",
    "city",
    "cuisine",
    "description",
    "lat",
    "lng",
    "rating",
    "open_hours",
    "is_open",
    "price_band",
}
DISH_COLUMNS = {
    "id",
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
}


@dataclass(frozen=True)
class ImportStats:
    restaurants_inserted: int
    restaurants_skipped: int
    dishes_inserted: int
    dishes_skipped: int


def _required(row: dict[str, str], key: str, filename: str, line: int) -> str:
    value = (row.get(key) or "").strip()
    if not value:
        raise ValueError(f"{filename}:{line}: required field {key!r} is blank")
    return value


def _decimal(
    value: str, key: str, filename: str, line: int, *, optional: bool = False
) -> Decimal | None:
    value = value or ""
    if optional and not value.strip():
        return None
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{filename}:{line}: field {key!r} must be numeric") from None
    if not number.is_finite():
        raise ValueError(f"{filename}:{line}: field {key!r} must be finite")
    return number


def _integer(value: str, key: str, filename: str, line: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{filename}:{line}: field {key!r} must be an integer") from None


def _boolean(value: str, key: str, filename: str, line: int) -> bool:
    normalized = (value or "").strip().lower()
    if normalized not in {"true", "false"}:
        raise ValueError(f"{filename}:{line}: field {key!r} must be true or false")
    return normalized == "true"


def _read_rows(path: Path, required_columns: set[str]) -> list[dict[str, str]]:
    if not path.is_file():
        raise ValueError(f"Dataset file does not exist: {path}")
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames is None or not required_columns.issubset(reader.fieldnames):
            missing = sorted(required_columns - set(reader.fieldnames or []))
            raise ValueError(f"{path.name}: missing required columns: {', '.join(missing)}")
        return list(reader)


def validate_dataset(dataset_dir: Path) -> DatasetRows:
    """Parse and validate the dataset without connecting to the database."""
    restaurant_rows = _read_rows(dataset_dir / "restaurants.csv", RESTAURANT_COLUMNS)
    dish_rows = _read_rows(dataset_dir / "dishes.csv", DISH_COLUMNS)
    restaurants: list[dict] = []
    restaurant_ids: set[str] = set()
    for line, row in enumerate(restaurant_rows, start=2):
        external_id = _required(row, "id", "restaurants.csv", line)
        if external_id in restaurant_ids:
            raise ValueError(f"restaurants.csv:{line}: duplicate restaurant id {external_id!r}")
        restaurant_ids.add(external_id)
        rating = _decimal(row["rating"], "rating", "restaurants.csv", line, optional=True)
        price_band_value = (row.get("price_band") or "").strip()
        price_band = (
            _integer(price_band_value, "price_band", "restaurants.csv", line)
            if price_band_value
            else None
        )
        if price_band is not None and not 1 <= price_band <= 4:
            raise ValueError(f"restaurants.csv:{line}: price_band must be between 1 and 4")
        if rating is not None and not 0 <= rating <= 5:
            raise ValueError(f"restaurants.csv:{line}: rating must be between 0 and 5")
        latitude = _decimal(row["lat"], "lat", "restaurants.csv", line, optional=True)
        longitude = _decimal(row["lng"], "lng", "restaurants.csv", line, optional=True)
        if latitude is not None and not -90 <= latitude <= 90:
            raise ValueError(f"restaurants.csv:{line}: latitude must be between -90 and 90")
        if longitude is not None and not -180 <= longitude <= 180:
            raise ValueError(f"restaurants.csv:{line}: longitude must be between -180 and 180")
        if len(external_id) > 20:
            raise ValueError(f"restaurants.csv:{line}: id exceeds 20 characters")
        restaurants.append(
            {
                "external_id": external_id,
                "name": _required(row, "name", "restaurants.csv", line),
                "city": _required(row, "city", "restaurants.csv", line),
                "cuisine": (row.get("cuisine") or "").strip() or None,
                "description": row["description"] or None,
                "latitude": latitude,
                "longitude": longitude,
                "rating": rating,
                "open_hours": (row.get("open_hours") or "").strip() or None,
                "is_open": _boolean(row["is_open"], "is_open", "restaurants.csv", line),
                "price_band": price_band,
            }
        )

    dishes: list[dict] = []
    dish_ids: set[str] = set()
    for line, row in enumerate(dish_rows, start=2):
        external_id = _required(row, "id", "dishes.csv", line)
        restaurant_external_id = _required(row, "restaurant_id", "dishes.csv", line)
        if external_id in dish_ids:
            raise ValueError(f"dishes.csv:{line}: duplicate dish id {external_id!r}")
        if restaurant_external_id not in restaurant_ids:
            raise ValueError(
                f"dishes.csv:{line}: unknown restaurant id {restaurant_external_id!r}"
            )
        dish_ids.add(external_id)
        veg_type = _required(row, "veg_type", "dishes.csv", line)
        if veg_type not in {"veg", "egg", "nonveg"}:
            raise ValueError(f"dishes.csv:{line}: invalid veg_type {veg_type!r}")
        spice_level = _integer(
            _required(row, "spice_level", "dishes.csv", line),
            "spice_level",
            "dishes.csv",
            line,
        )
        if not 0 <= spice_level <= 5:
            raise ValueError(f"dishes.csv:{line}: spice_level must be between 0 and 5")
        price = _decimal(_required(row, "price", "dishes.csv", line), "price", "dishes.csv", line)
        if price is None or price < 0:
            raise ValueError(f"dishes.csv:{line}: price must be nonnegative")
        if price.adjusted() > 7 or max(0, -price.as_tuple().exponent) > 2:
            raise ValueError(f"dishes.csv:{line}: price exceeds precision NUMERIC(10, 2)")
        prep_minutes = _integer(
            _required(row, "prep_minutes", "dishes.csv", line),
            "prep_minutes",
            "dishes.csv",
            line,
        )
        if prep_minutes <= 0:
            raise ValueError(f"dishes.csv:{line}: prep_minutes must be positive")
        rating = _decimal(row["rating"], "rating", "dishes.csv", line, optional=True)
        if rating is not None and not 0 <= rating <= 5:
            raise ValueError(f"dishes.csv:{line}: rating must be between 0 and 5")
        if len(external_id) > 20:
            raise ValueError(f"dishes.csv:{line}: id exceeds 20 characters")
        try:
            normalized_allergens = normalize_allergens(
                value.strip()
                for value in (row["allergens"] or "").split(";")
                if value.strip()
            )
        except ValueError as exc:
            raise ValueError(f"dishes.csv:{line}: {exc}") from None
        dishes.append(
            {
                "external_id": external_id,
                "restaurant_external_id": restaurant_external_id,
                "name": _required(row, "name", "dishes.csv", line),
                "veg_type": veg_type,
                "jain_friendly": _boolean(
                    row["jain_friendly"], "jain_friendly", "dishes.csv", line
                ),
                "spice_level": spice_level,
                "allergens": normalized_allergens,
                "price": price,
                "prep_minutes": prep_minutes,
                "rating": rating,
            }
        )
    return restaurants, dishes


def import_dataset(
    db: Session,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    *,
    validated_data: DatasetRows | None = None,
) -> ImportStats:
    restaurants, dishes = (
        validated_data if validated_data is not None else validate_dataset(dataset_dir)
    )
    with db.begin():
        existing_restaurant_ids = set(
            db.scalars(
                select(Restaurant.external_id).where(
                    Restaurant.external_id.in_([row["external_id"] for row in restaurants])
                )
            ).all()
        )
        new_restaurants = [
            Restaurant(**row)
            for row in restaurants
            if row["external_id"] not in existing_restaurant_ids
        ]
        db.add_all(new_restaurants)
        db.flush()
        all_restaurants = db.scalars(
            select(Restaurant).where(
                Restaurant.external_id.in_([row["external_id"] for row in restaurants])
            )
        ).all()
        restaurant_id_by_external_id = {
            restaurant.external_id: restaurant.id for restaurant in all_restaurants
        }
        existing_dish_ids = set(
            db.scalars(
                select(Dish.external_id).where(
                    Dish.external_id.in_([row["external_id"] for row in dishes])
                )
            ).all()
        )
        new_dishes = [
            Dish(
                external_id=row["external_id"],
                restaurant_id=restaurant_id_by_external_id[row["restaurant_external_id"]],
                name=row["name"],
                veg_type=row["veg_type"],
                jain_friendly=row["jain_friendly"],
                spice_level=row["spice_level"],
                allergens=row["allergens"],
                price=row["price"],
                prep_minutes=row["prep_minutes"],
                rating=row["rating"],
            )
            for row in dishes
            if row["external_id"] not in existing_dish_ids
        ]
        db.add_all(new_dishes)
        db.flush()
        return ImportStats(
            restaurants_inserted=len(new_restaurants),
            restaurants_skipped=len(restaurants) - len(new_restaurants),
            dishes_inserted=len(new_dishes),
            dishes_skipped=len(dishes) - len(new_dishes),
        )
