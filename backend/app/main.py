from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.commerce import router as commerce_router
from app.api.evaluation import router as evaluation_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers


app = FastAPI(
    title="Twiggy Genie API",
    description="Backend API for the Twiggy Genie food ordering assistant.",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

register_exception_handlers(app)
app.include_router(evaluation_router)
app.include_router(auth_router)
app.include_router(commerce_router)


@app.get("/health", tags=["health"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}
