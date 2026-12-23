"""Runtime settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # The app connects as a non-owner role so row-level security always applies.
    database_url: str = os.environ.get(
        "ENERSYNVRA_DATABASE_URL", "postgresql+psycopg://enersynvra_app:enersynvra_app@localhost:5432/enersynvra"
    )
    # Owner connection, used only for migrations and seeding.
    admin_database_url: str = os.environ.get(
        "ENERSYNVRA_ADMIN_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/enersynvra"
    )
    jwt_secret: str = os.environ.get("ENERSYNVRA_JWT_SECRET", "dev-only-change-me-in-production-0123456789")
    jwt_ttl_minutes: int = int(os.environ.get("ENERSYNVRA_JWT_TTL_MINUTES", "480"))
    cors_origins: tuple[str, ...] = tuple(
        o for o in os.environ.get("ENERSYNVRA_CORS_ORIGINS", "http://localhost:5173").split(",") if o
    )
    # "production" on any copy that is reachable from the internet.
    env: str = os.environ.get("ENERSYNVRA_ENV", "development")

    @property
    def production(self) -> bool:
        return self.env == "production"


DEV_JWT_SECRETS = {"dev-only-change-me-in-production-0123456789", "local-docker-secret-change-me-before-any-real-use"}


def production_problems(s: Settings) -> list[str]:
    """Reasons a production copy must not start. Empty on a copy that is safe to run in public."""
    if not s.production:
        return []
    problems = []
    if s.jwt_secret in DEV_JWT_SECRETS or len(s.jwt_secret) < 32:
        problems.append("ENERSYNVRA_JWT_SECRET must be set to a random value of at least 32 characters.")
    if ":enersynvra_app@" in s.database_url:
        problems.append("The app's database password is still the default; set ENERSYNVRA_APP_DB_PASSWORD.")
    if ":postgres@" in s.admin_database_url:
        problems.append("The database owner password is still the default; set POSTGRES_PASSWORD.")
    return problems


settings = Settings()
