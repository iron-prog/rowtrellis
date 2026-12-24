"""Environment-only application settings; credentials are never logged."""

from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DATAGUARD_", extra="ignore")

    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = "dataguard"
    db_user: str = "dataguard"
    db_password: SecretStr = SecretStr("")
    database_url: SecretStr | None = None
    storage_dir: Path = Path("./data")
    db_connect_timeout: int = Field(default=3, ge=1, le=30)
    session_ttl_minutes: int = Field(default=480, ge=5, le=1440)
    login_attempts_per_minute: int = Field(default=60, ge=10, le=600)

    job_max_pending_workspace: int = Field(default=20, ge=1, le=100)
    job_max_pending_global: int = Field(default=100, ge=1, le=500)
    job_max_attempts: int = Field(default=3, ge=1, le=10)
    job_lease_seconds: int = Field(default=60, ge=5, le=900)
    job_poll_seconds: float = Field(default=1.0, ge=0.1, le=30)
    job_statement_timeout_seconds: int = Field(default=120, ge=5, le=600)
    job_lock_timeout_seconds: int = Field(default=5, ge=1, le=60)

    @field_validator("database_url")
    @classmethod
    def validate_url(cls, raw: SecretStr | None) -> SecretStr | None:
        if raw is not None:
            try:
                url = make_url(raw.get_secret_value())
            except (ValueError, TypeError, ArgumentError):
                # Avoid echoing credentials embedded in invalid URLs.
                raise ValueError("database_url must be a valid PostgreSQL URL") from None
            if url.drivername != "postgresql+psycopg" or not url.database:
                raise ValueError("database_url must use postgresql+psycopg and name a database")
        return raw

    def sqlalchemy_url(self) -> URL:
        if self.database_url is not None:
            return make_url(self.database_url.get_secret_value())
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
