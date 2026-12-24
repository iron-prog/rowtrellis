"""Environment-only application settings; credentials are never logged."""

import re
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def read_secret(path: Path) -> SecretStr:
    """Read a bounded generated secret without putting its value in errors."""
    try:
        with path.open("rb") as stream:
            payload = stream.read(66)
        if len(payload) > 65:
            raise ValueError("Mounted secret exceeds its size limit")
        payload = payload.removesuffix(b"\n")
        value = payload.decode("ascii")
    except (OSError, UnicodeError):
        raise ValueError("Could not read the mounted secret file") from None
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Mounted secrets must contain exactly 64 lowercase hexadecimal characters")
    return SecretStr(value)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DATAGUARD_", extra="ignore", hide_input_in_errors=True
    )

    mode: Literal["development", "production"] = "development"
    public_host: str = "localhost"
    db_password_file: Path | None = None
    metrics_token_file: Path | None = None
    db_pool_size: int = Field(default=5, ge=1, le=20)
    db_max_overflow: int = Field(default=2, ge=0, le=10)
    db_statement_timeout_seconds: int = Field(default=120, ge=5, le=600)
    db_lock_timeout_seconds: int = Field(default=5, ge=1, le=60)
    db_idle_transaction_timeout_seconds: int = Field(default=180, ge=30, le=900)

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

    workspace_max_source_bytes: int = Field(default=268_435_456, ge=1, le=100 * 1024**3)
    workspace_max_retained_rows: int = Field(default=250_000, ge=1, le=10_000_000)
    workspace_max_artifacts: int = Field(default=2000, ge=1, le=100_000)
    workspace_max_jobs: int = Field(default=5000, ge=1, le=100_000)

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

    @model_validator(mode="after")
    def deployment_contract(self) -> "Settings":
        if self.db_password_file is not None:
            if self.database_url is not None or self.db_password.get_secret_value():
                raise ValueError("Choose either a DB password file or inline DB credentials")
            self.db_password = read_secret(self.db_password_file)
        if self.mode == "production":
            if self.db_password_file is None or self.database_url is not None:
                raise ValueError("Production requires a mounted database password file")
            if self.db_user not in {"dataguard_owner", "dataguard_app"}:
                raise ValueError("Production requires a dedicated database role")
            if self.db_name != "dataguard":
                raise ValueError("Production database must be named dataguard")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-]{0,252}", self.public_host):
                raise ValueError("Set an exact public DNS name or IPv4 address")
        return self

    def metrics_token(self) -> SecretStr | None:
        if self.metrics_token_file is not None:
            return read_secret(self.metrics_token_file)
        if self.mode == "production":
            raise ValueError("Production API requires a mounted metrics token file")
        return None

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
