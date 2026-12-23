from decimal import Decimal
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import create_database_schema, get_engine
from app.core.security import verify_access_token
from app.main import app
from app.models import User
from app.services.profile import normalize_allergens


@pytest.fixture
def client() -> TestClient:
    create_database_schema()
    return TestClient(app)


def _signup_body(email: str) -> dict[str, object]:
    return {
        "email": email,
        "password": "valid-password-123",
        "diet": "veg",
        "allergens": [" Tree Nuts ", "milk", "peanuts", "NUTS"],
        "city": "Pune",
        "budget": 450,
        "address": "  15 Demo Street  ",
    }


def test_signup_login_password_storage_and_isolation(client: TestClient) -> None:
    responses = []
    user_ids: list[UUID] = []
    try:
        for email in ("Demo+first@example.com", "Demo+second@example.com"):
            response = client.post("/api/auth/signup", json=_signup_body(email))
            assert response.status_code == 201
            responses.append(response.json())
            user_ids.append(verify_access_token(response.json()["access_token"]))

        assert responses[0]["expires_in"] == 7 * 24 * 60 * 60
        decoded = jwt.decode(
            responses[0]["access_token"],
            options={"verify_signature": False},
            algorithms=[settings.jwt_algorithm],
        )
        assert decoded["exp"] - decoded["iat"] == 7 * 24 * 60 * 60

        with Session(get_engine()) as db:
            users = [db.get(User, user_id) for user_id in user_ids]
            assert all(user is not None for user in users)
            first, second = users
            assert first.email == "demo+first@example.com"
            assert first.address == "15 Demo Street"
            assert first.allergens == ["tree_nut", "dairy", "peanut"]
            assert first.password_salt != second.password_salt
            assert first.password_hash != second.password_hash

        for response, expected_email in zip(
            responses, ("demo+first@example.com", "demo+second@example.com"), strict=True
        ):
            token = response["access_token"]
            profile = client.get(
                "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
            )
            assert profile.status_code == 200
            assert profile.json()["email"] == expected_email
            assert profile.json()["address"] == "15 Demo Street"
            assert profile.json()["allergens"] == ["tree_nut", "dairy", "peanut"]
            assert "password_salt" not in profile.json()
            assert "password_hash" not in profile.json()
            assert "password" not in profile.json()

        login = client.post(
            "/api/auth/login",
            json={"email": "DEMO+FIRST@EXAMPLE.COM", "password": "valid-password-123"},
        )
        assert login.status_code == 200
        assert verify_access_token(login.json()["access_token"]) == user_ids[0]
        assert login.json()["expires_in"] == 7 * 24 * 60 * 60

        wrong_password = client.post(
            "/api/auth/login",
            json={"email": "demo+first@example.com", "password": "wrong-password"},
        )
        unknown_email = client.post(
            "/api/auth/login",
            json={"email": "unknown@example.com", "password": "wrong-password"},
        )
        assert wrong_password.status_code == unknown_email.status_code == 401
        assert wrong_password.json() == unknown_email.json()

        duplicate = client.post(
            "/api/auth/signup", json=_signup_body("DEMO+FIRST@EXAMPLE.COM")
        )
        assert duplicate.status_code == 409
    finally:
        with Session(get_engine()) as db:
            for user_id in user_ids:
                user = db.get(User, user_id)
                if user is not None:
                    db.delete(user)
            db.commit()


def test_unsupported_chat_allergens_accumulate_per_authenticated_user(
    client: TestClient,
) -> None:
    email = f"allergen-safety-{uuid4()}@example.com"
    signup = client.post("/api/auth/signup", json=_signup_body(email))
    assert signup.status_code == 201
    headers = {"Authorization": f"Bearer {signup.json()['access_token']}"}
    user_id = verify_access_token(signup.json()["access_token"])
    other_signup = client.post(
        "/api/auth/signup", json=_signup_body(f"other-{uuid4()}@example.com")
    )
    assert other_signup.status_code == 201
    other_headers = {
        "Authorization": f"Bearer {other_signup.json()['access_token']}"
    }

    try:
        initial = client.get("/api/auth/allergen-safety", headers=headers)
        assert initial.status_code == 200
        assert initial.json() == {"unsupported_allergens": [], "blocked": False}

        updated = client.post(
            "/api/auth/allergen-safety",
            headers=headers,
            json={"unsupported_allergens": [" Sesame ", "FISH", "sesame"]},
        )
        assert updated.status_code == 200
        assert updated.json() == {
            "unsupported_allergens": ["fish", "sesame"],
            "blocked": True,
        }

        attempted_clear = client.post(
            "/api/auth/allergen-safety",
            headers=headers,
            json={"unsupported_allergens": []},
        )
        assert attempted_clear.json()["unsupported_allergens"] == ["fish", "sesame"]
        assert client.get(
            "/api/auth/allergen-safety", headers=other_headers
        ).json() == {"unsupported_allergens": [], "blocked": False}
        assert client.get("/api/auth/allergen-safety").status_code == 401
        assert (
            client.post(
                "/api/auth/allergen-safety",
                headers=headers,
                json={"unsupported_allergens": ["x" * 81]},
            ).status_code
            == 422
        )
    finally:
        other_id = verify_access_token(other_signup.json()["access_token"])
        with Session(get_engine()) as db:
            db.delete(db.get(User, user_id))
            db.delete(db.get(User, other_id))
            db.commit()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("email", "not-an-email"),
        ("password", "short"),
        ("password", "x" * 101),
        ("address", "x" * 201),
        ("allergens", ["fish"]),
        ("city", "Atlantis"),
    ],
)
def test_signup_rejects_invalid_email_password_profile_and_address(
    client: TestClient, field: str, value: object
) -> None:
    body = _signup_body("invalid-input@example.com")
    body[field] = value
    response = client.post("/api/auth/signup", json=body)
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("inputs", "expected"),
    [
        (
            [
                " PEANUTS ",
                "groundnut",
                "Groundnuts",
                "nuts",
                "tree nuts",
                "Tree-Nut",
                "milk",
                "lactose",
                "wheat",
                "soya",
                "eggs",
                "prawn",
                "shrimp",
            ],
            ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"],
        ),
        (["Dairy", " dairy ", "MILK"], ["dairy"]),
        ([], []),
    ],
)
def test_allergen_aliases_normalize_and_deduplicate(
    inputs: list[str], expected: list[str]
) -> None:
    assert normalize_allergens(inputs) == expected


def test_eval_token_rejects_unknown_city_and_unsupported_allergen(
    client: TestClient,
) -> None:
    base = {
        "diet": "veg",
        "allergens": [],
        "city": "Pune",
        "budget": 500,
    }
    unsupported = client.post(
        "/api/eval/token", json={**base, "allergens": ["sesame"]}
    )
    unknown_city = client.post(
        "/api/eval/token", json={**base, "city": "Atlantis"}
    )
    assert unsupported.status_code == 422
    assert "Unsupported allergen" in unsupported.json()["detail"][0]["msg"]
    assert unknown_city.status_code == 422
