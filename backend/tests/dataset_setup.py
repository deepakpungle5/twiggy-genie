from pathlib import Path

import pytest


REQUIRED_DATASET_FILES = ("restaurants.csv", "dishes.csv")


def resolve_dataset_dir(configured: str | None, default: Path) -> Path:
    if configured is None or not configured.strip():
        return default
    return Path(configured.strip()).expanduser()


def missing_dataset_files(dataset_dir: Path) -> tuple[str, ...]:
    return tuple(
        filename
        for filename in REQUIRED_DATASET_FILES
        if not (dataset_dir / filename).is_file()
    )


def require_dataset_files(dataset_dir: Path) -> None:
    missing = missing_dataset_files(dataset_dir)
    if missing:
        raise pytest.skip.Exception(
            "Dataset-dependent backend tests skipped: "
            f"{', '.join(missing)} not found in {dataset_dir}. "
            "Set DATASET_DIR to a directory containing restaurants.csv and dishes.csv."
        )
