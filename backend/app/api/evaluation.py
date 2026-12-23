from datetime import timedelta

from fastapi import APIRouter

from app.core.database import session_scope
from app.core.security import create_access_token
from app.models import User
from app.schemas.evaluation import EvaluationTokenRequest, EvaluationTokenResponse
from app.services.profile import require_dataset_city


router = APIRouter(prefix="/api/eval", tags=["evaluation"])


@router.post("/token", response_model=EvaluationTokenResponse)
def create_evaluation_token(
    profile: EvaluationTokenRequest,
) -> EvaluationTokenResponse:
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
