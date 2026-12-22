from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.dependencies import get_authenticated_user_id
from app.core.database import session_scope
from app.models import User
from app.schemas.evaluation import UserResponse


router = APIRouter(prefix="/api/auth", tags=["authentication"])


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
