from dataclasses import dataclass
from hashlib import sha256

from fastapi import HTTPException, Request, status
from sqlalchemy import case, delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import session_scope
from app.models import RateLimitBucket


@dataclass(frozen=True)
class RateLimitPolicy:
    scope: str
    subject: str | None
    limit: int
    window_seconds: int


def _subject_hash(scope: str, subject: str) -> str:
    return sha256(f"{scope}\0{subject}".encode("utf-8")).hexdigest()


def enforce_rate_limits(request: Request, policies: tuple[RateLimitPolicy, ...]) -> None:
    client = request.client
    if client is None or not client.host.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Request protection is temporarily unavailable.",
        )
    client_ip_hash = _subject_hash("client_ip", client.host.strip().lower())

    try:
        exceeded = False
        with session_scope() as db:
            db.execute(
                delete(RateLimitBucket).where(
                    RateLimitBucket.expires_at <= func.now()
                )
            )
            for policy in policies:
                subject = (
                    client_ip_hash
                    if policy.subject is None
                    else _subject_hash(policy.scope, policy.subject)
                )
                expires = RateLimitBucket.expires_at <= func.now()
                window = func.now() + func.make_interval(
                    0, 0, 0, 0, 0, 0, float(policy.window_seconds)
                )
                statement = (
                    insert(RateLimitBucket)
                    .values(
                        scope=policy.scope,
                        subject_hash=subject,
                        request_count=1,
                        expires_at=window,
                    )
                )
                statement = statement.on_conflict_do_update(
                    index_elements=[
                        RateLimitBucket.scope,
                        RateLimitBucket.subject_hash,
                    ],
                    set_={
                        "request_count": case(
                            (expires, 1),
                            else_=RateLimitBucket.request_count + 1,
                        ),
                        "expires_at": case(
                            (expires, window),
                            else_=RateLimitBucket.expires_at,
                        ),
                    },
                ).returning(RateLimitBucket.request_count)
                count = db.scalar(statement)
                if count is None:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Request protection is temporarily unavailable.",
                    )
                exceeded = exceeded or count > policy.limit
            db.commit()
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Request protection is temporarily unavailable.",
        ) from None

    if exceeded:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(max(policy.window_seconds for policy in policies))},
        )
