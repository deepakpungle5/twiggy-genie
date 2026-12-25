from collections.abc import Callable
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.database import get_engine
from app.core.security import InvalidCredentialsError, create_access_token, verify_access_token
from app.main import app
from app.models import Base, User
from app.schemas.evaluation import EvaluationTokenRequest


@pytest.fixture
def client(
    rate_limit_test_host_factory: Callable[[str], str],
) -> TestClient:
    host = rate_limit_test_host_factory("evaluation-client")
    return TestClient(app, client=(host, 54321))


@pytest.mark.parametrize(
    "profile",
    [
        {"diet": "vegan", "allergens": [], "city": "Pune", "budget": 500},
        {"diet": "veg", "allergens": [], "budget": 500},
        {"diet": "veg", "allergens": [], "city": "Pune", "budget": 0},
        {"diet": "veg", "allergens": [], "city": "Pune", "budget": -1},
        {
            "diet": "veg",
            "allergens": [],
            "city": "Pune",
            "budget": "not-a-number",
        },
    ],
)
def test_token_endpoint_rejects_invalid_profiles(
    client: TestClient, profile: dict[str, object]
) -> None:
    response = client.post("/api/eval/token", json=profile)

    assert response.status_code == 422


@pytest.fixture
def postgres_engine() -> Engine:
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    return engine


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_valid_profiles_are_persisted_and_get_fresh_tokens(
    client: TestClient, postgres_engine, diet: str
) -> None:
    profile = {
        "diet": diet,
        "allergens": ["peanuts"],
        "city": "Pune",
        "budget": 500,
    }
    created_user_ids: list[UUID] = []
    try:
        response = client.post("/api/eval/token", json=profile)
        assert response.status_code == 200
        assert response.json()["token_type"] == "bearer"
        token = response.json()["access_token"]
        assert response.json()["token"] == token
        assert response.json()["expires_in"] == 24 * 60 * 60
        user_id = verify_access_token(token)
        created_user_ids.append(user_id)

        with Session(postgres_engine) as db:
            user = db.get(User, user_id)
            assert user is not None
            assert user.diet == diet
            assert user.allergens == ["peanut"]
            assert user.city == "Pune"
            assert user.budget == Decimal("500.00")

        me_response = client.get(
            "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
        )
        assert me_response.status_code == 200
        assert me_response.json()["id"] == str(user_id)
        assert me_response.json()["diet"] == diet
        assert "password" not in me_response.json()

        repeated_response = client.post("/api/eval/token", json=profile)
        assert repeated_response.status_code == 200
        repeated_user_id = verify_access_token(
            repeated_response.json()["access_token"]
        )
        created_user_ids.append(repeated_user_id)
        assert repeated_user_id != user_id
    finally:
        with Session(postgres_engine) as db:
            for user_id in created_user_ids:
                user = db.get(User, user_id)
                if user is not None:
                    db.delete(user)
            db.commit()


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_schema_accepts_each_allowed_diet(diet: str) -> None:
    request = EvaluationTokenRequest.model_validate(
        {"diet": diet, "allergens": [], "city": "Pune", "budget": 500}
    )

    assert request.diet == diet
    assert request.budget == Decimal("500")


def test_schema_rejects_invalid_diet() -> None:
    with pytest.raises(ValidationError):
        EvaluationTokenRequest.model_validate(
            {"diet": "vegan", "allergens": [], "city": "Pune", "budget": 500}
        )


def test_schema_rejects_missing_city() -> None:
    with pytest.raises(ValidationError):
        EvaluationTokenRequest.model_validate(
            {"diet": "veg", "allergens": [], "budget": 500}
        )


@pytest.mark.parametrize("budget", [0, -1, "not-a-number"])
def test_schema_rejects_invalid_budget(budget: object) -> None:
    with pytest.raises(ValidationError):
        EvaluationTokenRequest.model_validate(
            {
                "diet": "veg",
                "allergens": [],
                "city": "Pune",
                "budget": budget,
            }
        )


def test_jwt_verification_rejects_tampered_token() -> None:
    token = create_access_token(UUID("00000000-0000-0000-0000-000000000001"))
    tampered_token = f"{token}tampered"

    with pytest.raises(InvalidCredentialsError):
        verify_access_token(tampered_token)


def test_jwt_verification_returns_subject() -> None:
    subject = UUID("00000000-0000-0000-0000-000000000001")

    assert verify_access_token(create_access_token(subject)) == subject


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
def test_auth_rejects_missing_or_invalid_bearer_token(
    client: TestClient, headers: dict[str, str]
) -> None:
    response = client.get("/api/auth/me", headers=headers)

    assert response.status_code == 401


def test_health_and_swagger_endpoints(client: TestClient) -> None:
    health_response = client.get("/health")
    docs_response = client.get("/docs")

    assert health_response.status_code == 200
    assert health_response.json() == {"status": "ok"}
    assert docs_response.status_code == 200
    assert "/api/eval/token" in app.openapi()["paths"]
