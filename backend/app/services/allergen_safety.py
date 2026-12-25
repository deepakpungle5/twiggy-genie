from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import OrderPreviewConfirmation, User


def get_unsupported_allergens(db: Session, user_id: UUID) -> list[str]:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=401, detail="Authenticated user no longer exists."
        )
    return sorted(set(user.unsupported_allergens or []))


def add_unsupported_allergens(
    db: Session, user_id: UUID, unsupported_allergens: list[str]
) -> list[str]:
    with db.begin():
        user = db.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None:
            raise HTTPException(
                status_code=401, detail="Authenticated user no longer exists."
            )
        current = set(user.unsupported_allergens or [])
        updated = sorted(current.union(unsupported_allergens))
        if updated != sorted(current):
            user.unsupported_allergens = updated
            db.execute(
                update(OrderPreviewConfirmation)
                .where(
                    OrderPreviewConfirmation.user_id == user_id,
                    OrderPreviewConfirmation.used_at.is_(None),
                )
                .values(used_at=datetime.now(UTC))
            )
    return updated


def clear_unsupported_allergens(db: Session, user_id: UUID) -> list[str]:
    with db.begin():
        user = db.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None:
            raise HTTPException(
                status_code=401, detail="Authenticated user no longer exists."
            )
        user.unsupported_allergens = []
        db.execute(
            update(OrderPreviewConfirmation)
            .where(
                OrderPreviewConfirmation.user_id == user_id,
                OrderPreviewConfirmation.used_at.is_(None),
            )
            .values(used_at=datetime.now(UTC))
        )
    return []
