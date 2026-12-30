"""Persistence Adapters (SRP): Exports PostgreSQL OLTP and ClickHouse OLAP repositories."""

from payment_project.adapters.db.clickhouse_repo import (
    ClickHouseTelemetryRepo,
    create_clickhouse_client,
)
from payment_project.adapters.db.postgres_read import PostgresReadRepository
from payment_project.adapters.db.postgres_write import (
    PostgresPaymentRepository,
    create_postgres_pool,
)

__all__ = [
    "ClickHouseTelemetryRepo",
    "PostgresPaymentRepository",
    "PostgresReadRepository",
    "create_clickhouse_client",
    "create_postgres_pool",
]
