from fastapi import APIRouter

from app.core.config import settings
from app.core.database import session_scope
from app.core.security import create_access_token
from app.models import User
from app.schemas.evaluation import EvaluationTokenRequest, TokenResponse


router = APIRouter(prefix="/api/eval", tags=["evaluation"])


@router.post("/token", response_model=TokenResponse)
def create_evaluation_token(
    profile: EvaluationTokenRequest,
) -> TokenResponse:
    user = User(
        diet=profile.diet,
        allergens=profile.allergens,
        city=profile.city,
        budget=profile.budget,
    )
    with session_scope() as db:
        db.add(user)
        db.commit()
        db.refresh(user)

    return TokenResponse(
        access_token=create_access_token(user.id),
        expires_in=settings.access_token_expire_minutes * 60,
    )
