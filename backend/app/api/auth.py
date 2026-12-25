from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.dependencies import get_authenticated_user_id
from app.core.database import session_scope
from app.core.passwords import hash_password, verify_password
from app.core.rate_limit import RateLimitPolicy, enforce_rate_limits
from app.core.security import create_access_token
from app.models import User
from app.schemas.evaluation import (
    ChatAllergenSafetyResponse,
    ChatAllergenSafetyUpdate,
    LoginRequest,
    TokenResponse,
    SignupRequest,
    UserResponse,
)
from app.services.allergen_safety import (
    add_unsupported_allergens,
    clear_unsupported_allergens,
    get_unsupported_allergens,
)
from app.services.profile import require_dataset_city


router = APIRouter(prefix="/api/auth", tags=["authentication"])
LOGIN_FAILURE = "Email or password is incorrect."


@router.post("/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, request: Request) -> TokenResponse:
    enforce_rate_limits(
        request,
        (
            RateLimitPolicy(
                scope="signup_ip",
                subject=None,
                limit=settings.signup_rate_limit_requests,
                window_seconds=settings.rate_limit_window_seconds,
            ),
            RateLimitPolicy(
                scope="signup_identity",
                subject=payload.email.strip().lower(),
                limit=settings.signup_identity_rate_limit_requests,
                window_seconds=settings.rate_limit_window_seconds,
            ),
        ),
    )
    salt, digest = hash_password(payload.password)
    with session_scope() as db:
        city = require_dataset_city(db, payload.city)
        if db.scalar(
            select(User.id).where(func.lower(User.email) == payload.email).limit(1)
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            )
        user = User(
            email=payload.email,
            password_salt=salt,
            password_hash=digest,
            address=payload.address,
            diet=payload.diet,
            allergens=payload.allergens,
            city=city,
            budget=payload.budget,
        )
        db.add(user)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            ) from None
        db.refresh(user)
        token = create_access_token(user.id, expires_delta=timedelta(days=7))
    return TokenResponse(access_token=token, expires_in=7 * 24 * 60 * 60)


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request) -> TokenResponse:
    enforce_rate_limits(
        request,
        (
            RateLimitPolicy(
                scope="login_ip",
                subject=None,
                limit=settings.login_rate_limit_requests,
                window_seconds=settings.rate_limit_window_seconds,
            ),
            RateLimitPolicy(
                scope="login_identity",
                subject=payload.email.strip().lower(),
                limit=settings.login_identity_rate_limit_requests,
                window_seconds=settings.rate_limit_window_seconds,
            ),
        ),
    )
    with session_scope() as db:
        user = db.scalar(
            select(User).where(func.lower(User.email) == payload.email).limit(1)
        )
        authenticated = verify_password(
            payload.password,
            user.password_salt if user is not None else None,
            user.password_hash if user is not None else None,
        )
        if not authenticated or user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=LOGIN_FAILURE,
                headers={"WWW-Authenticate": "Bearer"},
            )
        token = create_access_token(user.id, expires_delta=timedelta(days=7))
    return TokenResponse(access_token=token, expires_in=7 * 24 * 60 * 60)


@router.get("/me", response_model=UserResponse)
def read_current_user(
    user_id: Annotated[UUID, Depends(get_authenticated_user_id)],
) -> UserResponse:
    with session_scope() as db:
        user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return UserResponse.model_validate(user)


@router.get("/allergen-safety", response_model=ChatAllergenSafetyResponse)
def read_allergen_safety(
    user_id: Annotated[UUID, Depends(get_authenticated_user_id)],
) -> ChatAllergenSafetyResponse:
    with session_scope() as db:
        unsupported = get_unsupported_allergens(db, user_id)
    return ChatAllergenSafetyResponse(
        unsupported_allergens=unsupported,
        blocked=bool(unsupported),
    )


@router.post("/allergen-safety", response_model=ChatAllergenSafetyResponse)
def update_allergen_safety(
    request: ChatAllergenSafetyUpdate,
    user_id: Annotated[UUID, Depends(get_authenticated_user_id)],
) -> ChatAllergenSafetyResponse:
    with session_scope() as db:
        unsupported = add_unsupported_allergens(
            db, user_id, request.unsupported_allergens
        )
    return ChatAllergenSafetyResponse(
        unsupported_allergens=unsupported,
        blocked=bool(unsupported),
    )


@router.delete("/allergen-safety", response_model=ChatAllergenSafetyResponse)
def clear_allergen_safety(
    user_id: Annotated[UUID, Depends(get_authenticated_user_id)],
) -> ChatAllergenSafetyResponse:
    with session_scope() as db:
        unsupported = clear_unsupported_allergens(db, user_id)
    return ChatAllergenSafetyResponse(
        unsupported_allergens=unsupported,
        blocked=bool(unsupported),
    )
