"""Application settings loaded from environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for apps/api."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://lacasadeljean:lacasadeljean@localhost:5432/lacasadeljean_v2"
    media_root: str = "storage/media"
    cors_origins: str = "http://127.0.0.1:4200,http://localhost:4200"
    jwt_secret_key: str = "dev-only-insecure-jwt-secret-change-me-before-production"
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 60
    hermes_mcp_shared_secret: str = ""
    mcp_session_ttl_minutes: int = 5
    session_cookie_name: str = "lcdj_session"
    csrf_cookie_name: str = "lcdj_csrf_token"
    csrf_header_name: str = "X-CSRF-Token"
    cookie_secure: bool | None = None
    service_log_retention_days: int = 30
    superadmin_owner_telegram_id: int = 5934098780
    superadmin_owner_email: str = "kjmg2325@gmail.com"
    public_web_base_url: str = "https://lacasadeljean.mena.date"
    activation_token_ttl_minutes: int = 15
    activation_request_cooldown_seconds: int = 60
    activation_request_max_per_hour: int = 5
    activation_consume_max_attempts_per_window: int = 10
    activation_consume_window_seconds: int = 900
    telegram_bot_token: str = ""
    telegram_allowed_users: str = ""

    @property
    def cors_origins_list(self) -> list[str]:
        """Return parsed list of allowed CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
