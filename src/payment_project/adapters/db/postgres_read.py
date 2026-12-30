"""Adapter Pattern + CQRS Read: Read-only PostgreSQL queries for OLTP inspection."""

from __future__ import annotations

from typing import Any

from payment_project.adapters.db.postgres_write import SqlPoolProtocol

_LIST_ACTIVE_DOWNTIMES_SQL = """
SELECT provider, external_downtime_id, status, severity, payment_method,
       issuer_bank_code, window_start, window_end, provider_updated_at
FROM bank_downtime_events
WHERE status = 'ACTIVE'
ORDER BY provider_updated_at DESC
LIMIT %(limit)s
"""


class PostgresReadRepository:
    """Read-side PostgreSQL repository separated cleanly from write/outbox transactions."""

    def __init__(self, pool: SqlPoolProtocol) -> None:
        self._pool = pool

    def list_active_downtimes(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Return currently active official bank downtime notices stored in PostgreSQL."""
        with self._pool.connection() as conn:
            rows = conn.execute(_LIST_ACTIVE_DOWNTIMES_SQL, {"limit": max(1, limit)}).fetchall()
        return [
            {
                "provider": str(r[0]),
                "external_downtime_id": str(r[1]),
                "status": str(r[2]),
                "severity": str(r[3]),
                "payment_method": str(r[4]),
                "issuer_bank_code": str(r[5]),
                "window_start": r[6],
                "window_end": r[7],
                "provider_updated_at": r[8],
            }
            for r in rows
        ]
