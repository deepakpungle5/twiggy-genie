import pytest

from app.core.testing_database import require_test_database_url, validate_test_database_url
from app.services.dataset_import import DEFAULT_DATASET_DIR
from dataset_setup import (
    missing_dataset_files,
    require_dataset_files,
    resolve_dataset_dir,
)


def test_test_database_url_is_required_without_database_fallback() -> None:
    with pytest.raises(ValueError, match="must be explicitly set"):
        validate_test_database_url(None)
    with pytest.raises(ValueError, match="must be explicitly set"):
        validate_test_database_url("")


def test_database_url_is_not_used_when_test_database_url_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://localhost/twiggy_genie_test",
    )

    with pytest.raises(ValueError, match="must be explicitly set"):
        require_test_database_url()


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://db.example.invalid/twiggy_test",
        "postgresql+psycopg://192.0.2.10/twiggy_test",
        "postgresql+psycopg://[2001:db8::1]/twiggy_test",
    ],
)
def test_test_database_url_rejects_remote_hosts(url: str) -> None:
    with pytest.raises(ValueError, match="localhost or a loopback"):
        validate_test_database_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://localhost/twiggy",
        "postgresql+psycopg://localhost/",
    ],
)
def test_test_database_url_requires_test_database_name(url: str) -> None:
    with pytest.raises(ValueError, match="database name must contain"):
        validate_test_database_url(url)


def test_test_database_url_accepts_local_postgresql_test_database() -> None:
    url = "postgresql+psycopg://localhost/twiggy_local_test"
    assert validate_test_database_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "not-a-postgresql-url",
        "postgresql+psycopg://localhost:invalid/twiggy_test",
        "postgresql+psycopg://localhost:70000/twiggy_test",
    ],
)
def test_test_database_url_rejects_invalid_urls(url: str) -> None:
    with pytest.raises(ValueError, match="valid PostgreSQL URL"):
        validate_test_database_url(url)


def test_test_database_url_rejects_host_override_query_options() -> None:
    with pytest.raises(ValueError, match="cannot override its local host"):
        validate_test_database_url(
            "postgresql+psycopg://localhost/twiggy_test?host=remote.example.invalid"
        )


def test_test_database_url_validation_errors_do_not_echo_credentials() -> None:
    url = "postgresql+psycopg://user:private-value@remote.example/twiggy_test"
    with pytest.raises(ValueError) as error:
        validate_test_database_url(url)
    assert "private-value" not in str(error.value)


def test_dataset_dir_override_is_used_and_empty_override_uses_default(
    tmp_path,
) -> None:
    override = tmp_path / "custom-data"
    assert resolve_dataset_dir(str(override), DEFAULT_DATASET_DIR) == override
    assert resolve_dataset_dir("", DEFAULT_DATASET_DIR) == DEFAULT_DATASET_DIR
    assert resolve_dataset_dir(None, DEFAULT_DATASET_DIR) == DEFAULT_DATASET_DIR


def test_missing_dataset_files_are_reported_without_opening_a_database(
    tmp_path,
) -> None:
    (tmp_path / "restaurants.csv").write_text("id\n", encoding="utf-8")

    assert missing_dataset_files(tmp_path) == ("dishes.csv",)
    with pytest.raises(pytest.skip.Exception, match="DATASET_DIR"):
        require_dataset_files(tmp_path)
