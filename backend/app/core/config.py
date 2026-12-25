from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        validate_default=True,
    )

    database_url: str = Field(default="", min_length=1)
    jwt_secret_key: SecretStr = Field(default=SecretStr(""), min_length=32)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    access_token_expire_minutes: int = Field(default=60, gt=0)
    order_step_seconds: int = Field(default=60, gt=0)
    rate_limit_window_seconds: int = Field(default=900, gt=0, le=86400)
    signup_rate_limit_requests: int = Field(default=10, gt=0)
    signup_identity_rate_limit_requests: int = Field(default=3, gt=0)
    login_rate_limit_requests: int = Field(default=60, gt=0)
    login_identity_rate_limit_requests: int = Field(default=5, gt=0)
    evaluation_rate_limit_requests: int = Field(default=10, gt=0)
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    mcp_allowed_hosts: list[str] = Field(
        default_factory=lambda: ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    )
    mcp_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:*",
            "http://localhost:*",
            "http://[::1]:*",
        ]
    )


settings = Settings()
