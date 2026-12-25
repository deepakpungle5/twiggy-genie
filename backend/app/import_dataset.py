import argparse
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from app.core.testing_database import create_test_engine
from app.services.dataset_import import DEFAULT_DATASET_DIR, import_dataset, validate_dataset


def main() -> None:
    parser = argparse.ArgumentParser(description="Import Twiggy Genie restaurant and dish CSV data.")
    parser.add_argument(
        "dataset_dir",
        nargs="?",
        type=Path,
        default=DEFAULT_DATASET_DIR,
        help="Directory containing restaurants.csv and dishes.csv.",
    )
    args = parser.parse_args()
    engine = create_test_engine()
    try:
        restaurants, dishes = validate_dataset(args.dataset_dir)
        with sessionmaker(bind=engine, expire_on_commit=False)() as db:
            stats = import_dataset(
                db,
                args.dataset_dir,
                validated_data=(restaurants, dishes),
            )
    finally:
        engine.dispose()
    print(
        f"Validated {len(restaurants)} restaurants and {len(dishes)} dishes; "
        f"inserted {stats.restaurants_inserted} restaurants and {stats.dishes_inserted} dishes; "
        f"skipped {stats.restaurants_skipped} existing restaurants and "
        f"{stats.dishes_skipped} existing dishes."
    )


if __name__ == "__main__":
    main()
