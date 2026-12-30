"""Configuration Settings (SRP): Typed Pydantic Settings for Postgres, Redis, CH, and ONNX."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-backed runtime settings keeping secrets and DSNs out of source code."""

    model_config = SettingsConfigDict(
        env_prefix="PAYMENT_PROJECT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = "local"
    postgres_dsn: str = ""
    redis_url: str = ""
    redis_timeout_ms: int = Field(default=15, ge=1, le=5000)
    downtime_default_ttl_seconds: int = Field(default=1800, ge=60)

    clickhouse_host: str = ""
    clickhouse_port: int = Field(default=8123, ge=1, le=65535)
    clickhouse_user: str = "default"
    clickhouse_password: str = ""
    clickhouse_db: str = "paymentproject"

    razorpay_webhook_secret: str = ""
    cashfree_webhook_secret: str = ""

    ato_model_path: Path = Path("data/processed/models/ato_lgbm_v1.onnx")
    cod_model_path: Path = Path("data/processed/models/cod_rto_lgbm_v1.onnx")
    npci_parquet_dir: Path = Path("data/processed/npci")

    outbox_batch_size: int = Field(default=100, ge=1, le=5000)
    outbox_poll_interval_seconds: float = Field(default=1.0, gt=0.0, le=60.0)
    outbox_max_attempts: int = Field(default=5, ge=1, le=50)
