"""Application configuration and database URL normalization for Axiom."""

from __future__ import annotations

import importlib.util
import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any


def normalize_database_url(raw_url: str | None = None) -> str:
    """
    Normalize DATABASE_URL for SQLAlchemy 2.x across Supabase PostgreSQL and SQLite.

    - Converts legacy `postgres://` to `postgresql://`.
    - Selects `postgresql+psycopg` or `postgresql+psycopg2` depending on installed driver.
    - Enforces `sslmode=require` on remote PostgreSQL connections (e.g., Supabase).
    - Falls back to local SQLite (`sqlite:///finances.db`) when unset.
    """
    url = (raw_url if raw_url is not None else os.getenv("DATABASE_URL", "")).strip()
    if not url:
        return "sqlite:///finances.db"

    if url.startswith("sqlite"):
        return url

    has_psycopg3 = importlib.util.find_spec("psycopg") is not None
    has_psycopg2 = importlib.util.find_spec("psycopg2") is not None

    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)

    if url.startswith("postgresql+psycopg://") and not has_psycopg3 and has_psycopg2:
        url = url.replace("postgresql+psycopg://", "postgresql+psycopg2://", 1)
    elif url.startswith("postgresql+psycopg2://") and not has_psycopg2 and has_psycopg3:
        url = url.replace("postgresql+psycopg2://", "postgresql+psycopg://", 1)
    elif url.startswith("postgresql://"):
        if has_psycopg3:
            url = url.replace("postgresql://", "postgresql+psycopg://", 1)
        elif has_psycopg2:
            url = url.replace("postgresql://", "postgresql+psycopg2://", 1)

    if "postgresql" in url and "sslmode=" not in url:
        is_local = any(host in url for host in ("@localhost", "@127.0.0.1", "@[::1]"))
        if not is_local:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}sslmode=require"

    return url


def build_engine_options(database_url: str) -> dict[str, Any]:
    """Return SQLAlchemy create_engine keyword arguments for the given URL."""
    if database_url.startswith("sqlite"):
        options: dict[str, Any] = {
            "connect_args": {"check_same_thread": False},
            "future": True,
        }
        return options

    return {
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "future": True,
    }


def _parse_cors_origins(raw: str | None) -> list[str]:
    if raw:
        return [origin.strip() for origin in raw.split(",") if origin.strip()]
    return [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "https://finance-analysis-tool.vercel.app",
    ]


DEV_ONLY_SECRET = "axiom-dev-only-secret-not-for-production-use"
MIN_SECRET_BYTES = 32


class ConfigurationError(RuntimeError):
    """Raised at startup when the runtime environment is unsafe to serve traffic."""


def _resolve_secret_key(environment: str) -> str:
    """Return SECRET_KEY, refusing to fall back to a known value in production.

    A hardcoded fallback secret lets anyone mint valid session tokens, so in
    production a missing or short key is a startup failure, not a warning.
    """
    secret = os.getenv("SECRET_KEY", "").strip()
    if environment == "production":
        if not secret:
            raise ConfigurationError("SECRET_KEY must be set in production.")
        if len(secret.encode("utf-8")) < MIN_SECRET_BYTES:
            raise ConfigurationError(f"SECRET_KEY must be at least {MIN_SECRET_BYTES} bytes.")
        return secret
    return secret or DEV_ONLY_SECRET


def _default_environment() -> str:
    return os.getenv("AXIOM_ENV", "production" if os.getenv("VERCEL") else "development").strip().lower()


@dataclass(frozen=True)
class Settings:
    """Environment-aware application settings."""

    app_name: str = "Axiom Financial Analytics API"
    app_version: str = "2.0.0"
    environment: str = field(default_factory=_default_environment)
    database_url: str = field(default_factory=normalize_database_url)
    secret_key: str = ""
    jwt_algorithm: str = "HS256"
    jwt_expiry_minutes: int = field(
        default_factory=lambda: int(os.getenv("JWT_EXPIRY_MINUTES", str(60 * 24 * 7)))
    )
    auth_cookie_name: str = "axiom_session"
    cookie_secure: bool = field(
        default_factory=lambda: os.getenv("COOKIE_SECURE", "").lower() == "true" or bool(os.getenv("VERCEL"))
    )
    cors_origins: list[str] = field(default_factory=lambda: _parse_cors_origins(os.getenv("CORS_ORIGINS")))
    # Each "Try the demo" click gets its own seeded workspace, deleted after this TTL.
    demo_sandbox_ttl_hours: int = field(
        default_factory=lambda: int(os.getenv("DEMO_SANDBOX_TTL_HOURS", "24"))
    )
    # Upper bound on live sandboxes so the public demo endpoint cannot fill the database.
    demo_sandbox_max_active: int = field(
        default_factory=lambda: int(os.getenv("DEMO_SANDBOX_MAX_ACTIVE", "200"))
    )
    # Matches Stripe's documented retention window for idempotency keys.
    idempotency_ttl_hours: int = field(default_factory=lambda: int(os.getenv("IDEMPOTENCY_TTL_HOURS", "24")))

    def __post_init__(self) -> None:
        if not self.secret_key:
            object.__setattr__(self, "secret_key", _resolve_secret_key(self.environment))

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
