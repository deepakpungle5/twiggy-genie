from collections.abc import Callable
from decimal import Decimal
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, inspect, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import create_database_schema, get_engine
from app.core.rate_limit import _subject_hash
from app.core.security import verify_access_token
from app.core.testing_database import create_test_engine
from app.evaluate_intents import evaluation_rate_limit_scope
from app.evaluation.backend_probe import (
    EvaluationRateLimitASGI,
    EvaluationRateLimitOverride,
    rate_limit_schema_is_ready,
)
from app.main import app
from app.models import RateLimitBucket, User
from app.services.profile import normalize_allergens


@pytest.fixture
def client(
    rate_limit_test_host_factory: Callable[[str], str],
) -> TestClient:
    create_database_schema()
    host = rate_limit_test_host_factory("auth-client")
    return TestClient(app, client=(host, 54321))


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


def _cleanup_rate_limit_buckets(
    db: Session,
    client_host: str,
    *,
    scopes: set[str],
    identities: tuple[str, ...] = (),
) -> None:
    ip_scopes = {"signup_ip", "login_ip", "evaluation_ip"}
    ip_hash = _subject_hash("client_ip", client_host.strip().lower())
    for scope in scopes:
        subjects = (
            {ip_hash}
            if scope in ip_scopes
            else {
                _subject_hash(scope, identity.strip().lower())
                for identity in identities
            }
        )
        for subject_hash in subjects:
            db.execute(
                delete(RateLimitBucket).where(
                    RateLimitBucket.scope == scope,
                    RateLimitBucket.subject_hash == subject_hash,
                )
            )


def test_signup_login_password_storage_and_isolation(client: TestClient) -> None:
    run_id = uuid4().hex
    signup_emails = (
        f"Demo+first-{run_id}@example.com",
        f"Demo+second-{run_id}@example.com",
    )
    emails = tuple(email.lower() for email in signup_emails)
    responses = []
    user_ids: list[UUID] = []
    try:
        for email in signup_emails:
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
            assert first.email == emails[0]
            assert first.address == "15 Demo Street"
            assert first.allergens == ["tree_nut", "dairy", "peanut"]
            assert first.password_salt != second.password_salt
            assert first.password_hash != second.password_hash

        for response, expected_email in zip(responses, emails, strict=True):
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
            json={"email": emails[0].upper(), "password": "valid-password-123"},
        )
        assert login.status_code == 200
        assert verify_access_token(login.json()["access_token"]) == user_ids[0]
        assert login.json()["expires_in"] == 7 * 24 * 60 * 60

        wrong_password = client.post(
            "/api/auth/login",
            json={"email": emails[0], "password": "wrong-password"},
        )
        unknown_email = client.post(
            "/api/auth/login",
            json={
                "email": f"unknown-{run_id}@example.com",
                "password": "wrong-password",
            },
        )
        assert wrong_password.status_code == unknown_email.status_code == 401
        assert wrong_password.json() == unknown_email.json()

        duplicate = client.post(
            "/api/auth/signup", json=_signup_body(emails[0].upper())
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
        assert client.delete("/api/auth/allergen-safety").status_code == 401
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
    body = _signup_body(f"invalid-input-{uuid4()}@example.com")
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


def test_public_account_and_evaluation_endpoints_return_429(
    monkeypatch: pytest.MonkeyPatch,
    rate_limit_test_host_factory: Callable[[str], str],
) -> None:
    client_host = rate_limit_test_host_factory("public-endpoint-limits")
    client = TestClient(app, client=(client_host, 54321))
    monkeypatch.setattr(settings, "signup_rate_limit_requests", 1)
    monkeypatch.setattr(settings, "signup_identity_rate_limit_requests", 5)
    monkeypatch.setattr(settings, "login_rate_limit_requests", 1)
    monkeypatch.setattr(settings, "login_identity_rate_limit_requests", 5)
    monkeypatch.setattr(settings, "evaluation_rate_limit_requests", 1)

    email = f"rate-limit-{uuid4()}@example.com"
    other_email = f"other-{uuid4()}@example.com"
    user_ids: list[UUID] = []
    try:
        signup = client.post("/api/auth/signup", json=_signup_body(email))
        assert signup.status_code == 201
        user_ids.append(verify_access_token(signup.json()["access_token"]))

        blocked_signup = client.post(
            "/api/auth/signup", json=_signup_body(other_email)
        )
        assert blocked_signup.status_code == 429
        assert blocked_signup.headers["retry-after"] == "900"

        login = client.post(
            "/api/auth/login",
            json={"email": email, "password": "valid-password-123"},
        )
        assert login.status_code == 200
        blocked_login = client.post(
            "/api/auth/login",
            json={"email": email, "password": "valid-password-123"},
        )
        assert blocked_login.status_code == 429
        assert "access_token" not in blocked_login.json()

        profile = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}
        evaluation = client.post("/api/eval/token", json=profile)
        assert evaluation.status_code == 200
        user_ids.append(verify_access_token(evaluation.json()["access_token"]))
        blocked_evaluation = client.post("/api/eval/token", json=profile)
        assert blocked_evaluation.status_code == 429
        assert "access_token" not in blocked_evaluation.json()
    finally:
        with Session(get_engine()) as db:
            for user_id in user_ids:
                user = db.get(User, user_id)
                if user is not None:
                    db.delete(user)
            _cleanup_rate_limit_buckets(
                db,
                client_host,
                scopes={
                    "signup_ip",
                    "signup_identity",
                    "login_ip",
                    "login_identity",
                    "evaluation_ip",
                },
                identities=(email, other_email),
            )
            db.commit()


def test_test_clients_isolate_ip_buckets_and_share_within_one_test(
    monkeypatch: pytest.MonkeyPatch,
    rate_limit_test_host_factory: Callable[[str], str],
) -> None:
    monkeypatch.setattr(settings, "evaluation_rate_limit_requests", 1)
    first_host = rate_limit_test_host_factory("first-test-client")
    second_host = rate_limit_test_host_factory("second-test-client")
    assert first_host != second_host
    first_client = TestClient(app, client=(first_host, 54321))
    second_client = TestClient(app, client=(second_host, 54321))
    profile = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}
    user_ids: list[UUID] = []

    try:
        first_response = first_client.post("/api/eval/token", json=profile)
        assert first_response.status_code == 200
        user_ids.append(verify_access_token(first_response.json()["access_token"]))

        blocked_repeat = first_client.post("/api/eval/token", json=profile)
        assert blocked_repeat.status_code == 429
        assert blocked_repeat.headers["retry-after"] == "900"

        second_response = second_client.post("/api/eval/token", json=profile)
        assert second_response.status_code == 200
        user_ids.append(verify_access_token(second_response.json()["access_token"]))
    finally:
        with Session(get_engine()) as db:
            for user_id in user_ids:
                user = db.get(User, user_id)
                if user is not None:
                    db.delete(user)
            db.commit()


def test_schema_only_provisions_rate_limit_storage_in_an_isolated_schema() -> None:
    test_engine = create_test_engine()
    schema_name = f"rate_limit_test_{uuid4().hex}"
    isolated_engine = None
    schema_created = False

    try:
        with test_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        schema_created = True
        isolated_engine = create_engine(
            test_engine.url,
            connect_args={"options": f"-csearch_path={schema_name}"},
        )
        create_database_schema(
            isolated_engine,
            apply_compatibility_updates=False,
        )
        assert rate_limit_schema_is_ready(inspect(isolated_engine))
    finally:
        if isolated_engine is not None:
            isolated_engine.dispose()
        if schema_created:
            with test_engine.begin() as connection:
                connection.execute(
                    text(f'DROP SCHEMA "{schema_name}" CASCADE')
                )
        test_engine.dispose()


def test_rate_limit_endpoint_works_after_schema_initialization(
    rate_limit_test_host_factory: Callable[[str], str],
) -> None:
    client_host = rate_limit_test_host_factory("schema-initialized-endpoint")
    client = TestClient(app, client=(client_host, 54321))
    schema = inspect(get_engine())
    assert schema.has_table("rate_limit_buckets")
    assert {
        column["name"] for column in schema.get_columns("rate_limit_buckets")
    } >= {"scope", "subject_hash", "request_count", "expires_at"}
    assert set(
        schema.get_pk_constraint("rate_limit_buckets")["constrained_columns"]
    ) == {"scope", "subject_hash"}

    profile = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}
    user_id: UUID | None = None
    try:
        response = client.post("/api/eval/token", json=profile)
        assert response.status_code == 200
        user_id = verify_access_token(response.json()["access_token"])
    finally:
        with Session(get_engine()) as db:
            if user_id is not None:
                user = db.get(User, user_id)
                if user is not None:
                    db.delete(user)
            _cleanup_rate_limit_buckets(
                db,
                client_host,
                scopes={"evaluation_ip"},
            )
            db.commit()


def test_evaluation_limit_allows_focused_request_and_all_40_intent_tokens(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    rate_limit_test_host_factory: Callable[[str], str],
) -> None:
    override = EvaluationRateLimitOverride()
    client_host = rate_limit_test_host_factory("evaluation-41-limit")
    client = TestClient(
        EvaluationRateLimitASGI(app, override),
        client=(client_host, 54321),
    )
    monkeypatch.setattr(settings, "evaluation_rate_limit_requests", 10)
    profile = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 500}
    user_ids: list[UUID] = []
    issued_tokens: list[str] = []

    try:
        with evaluation_rate_limit_scope(41, override) as limit:
            assert limit == 41
            for _ in range(41):
                response = client.post("/api/eval/token", json=profile)
                assert response.status_code == 200
                issued_tokens.append(response.json()["access_token"])
                user_ids.append(verify_access_token(issued_tokens[-1]))

            blocked = client.post("/api/eval/token", json=profile)
            assert blocked.status_code == 429
            assert blocked.headers["retry-after"] == "900"
            assert "access_token" not in blocked.json()
            assert not any(token in blocked.text for token in issued_tokens)
            assert not any(token in caplog.text for token in issued_tokens)
    finally:
        with Session(get_engine()) as db:
            for user_id in user_ids:
                user = db.get(User, user_id)
                if user is not None:
                    db.delete(user)
            _cleanup_rate_limit_buckets(
                db,
                client_host,
                scopes={"evaluation_ip"},
            )
            db.commit()
