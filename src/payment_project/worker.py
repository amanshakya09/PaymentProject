"""Composition Root Worker (SRP): Polls PostgreSQL SKIP LOCKED outbox into ClickHouse OLAP."""

from __future__ import annotations

import logging
import time

from payment_project.adapters.db.clickhouse_repo import (
    ClickHouseTelemetryRepo,
    create_clickhouse_client,
)
from payment_project.adapters.db.postgres_write import (
    PostgresPaymentRepository,
    create_postgres_pool,
)
from payment_project.application.outbox_relay import OutboxRelayService
from payment_project.config import Settings

_LOGGER = logging.getLogger(__name__)


def run_worker_loop(
    settings: Settings | None = None,
    *,
    max_iterations: int | None = None,
) -> None:
    """Run standalone outbox-worker process polling PostgreSQL -> ClickHouse."""
    cfg = settings or Settings()
    if not cfg.postgres_dsn or not cfg.clickhouse_host:
        raise RuntimeError(
            "PAYMENT_PROJECT_POSTGRES_DSN and PAYMENT_PROJECT_CLICKHOUSE_HOST are required."
        )
    pool = create_postgres_pool(cfg.postgres_dsn)
    ch_client = create_clickhouse_client(
        host=cfg.clickhouse_host,
        port=cfg.clickhouse_port,
        username=cfg.clickhouse_user,
        password=cfg.clickhouse_password,
        database=cfg.clickhouse_db,
    )
    service = OutboxRelayService(
        PostgresPaymentRepository(pool),
        ClickHouseTelemetryRepo(ch_client),
        batch_size=cfg.outbox_batch_size,
        max_attempts=cfg.outbox_max_attempts,
    )
    _LOGGER.info("Starting outbox-worker poll loop.")
    iterations = 0
    try:
        while max_iterations is None or iterations < max_iterations:
            relayed = service.run_once()
            iterations += 1
            if relayed == 0 and (max_iterations is None or iterations < max_iterations):
                time.sleep(cfg.outbox_poll_interval_seconds)
    except KeyboardInterrupt:
        _LOGGER.info("Stopping outbox-worker gracefully.")
    finally:
        pool.close()


if __name__ == "__main__":
    run_worker_loop()
