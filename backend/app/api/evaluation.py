from datetime import timedelta

from fastapi import APIRouter, Request

from app.core.config import settings
from app.core.database import session_scope
from app.core.rate_limit import RateLimitPolicy, enforce_rate_limits
from app.core.security import create_access_token
from app.models import User
from app.schemas.evaluation import EvaluationTokenRequest, EvaluationTokenResponse
from app.services.profile import require_dataset_city


router = APIRouter(prefix="/api/eval", tags=["evaluation"])


@router.post("/token", response_model=EvaluationTokenResponse)
def create_evaluation_token(
    request: Request,
    profile: EvaluationTokenRequest,
) -> EvaluationTokenResponse:
    scoped_limit = getattr(request.state, "evaluation_rate_limit_override", None)
    limit = (
        scoped_limit
        if isinstance(scoped_limit, int) and not isinstance(scoped_limit, bool)
        else settings.evaluation_rate_limit_requests
    )
    enforce_rate_limits(
        request,
        (
            RateLimitPolicy(
                scope="evaluation_ip",
                subject=None,
                limit=limit,
                window_seconds=settings.rate_limit_window_seconds,
            ),
        ),
    )
    token: str
    user = User(
        diet=profile.diet,
        allergens=profile.allergens,
        city=profile.city,
        budget=profile.budget,
    )
    with session_scope() as db:
        user.city = require_dataset_city(db, profile.city)
        db.add(user)
        db.commit()
        db.refresh(user)
        token = create_access_token(user.id, expires_delta=timedelta(hours=24))

    return EvaluationTokenResponse(
        access_token=token,
        token=token,
        expires_in=24 * 60 * 60,
    )
