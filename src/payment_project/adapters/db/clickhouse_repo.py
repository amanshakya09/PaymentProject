"""Adapter Pattern + SRP: ClickHouse OLAP repository for Live Bank Outage Radar and outbox sink."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

import clickhouse_connect

from payment_project.domain.models import BankRadarRow, OutboxEventRecord

_RADAR_SUMMARY_SQL = """
SELECT
    gateway,
    payment_rail,
    issuer_bank_code,
    toUInt64(sum(ok_count)) AS ok_total,
    toUInt64(sum(bd_count)) AS bd_total,
    toUInt64(sum(td_count)) AS td_total
FROM paymentproject.payment_radar_events
WHERE event_ts >= now64(3, 'UTC') - toIntervalMinute(%(lookback_minutes)s)
GROUP BY gateway, payment_rail, issuer_bank_code
ORDER BY td_total DESC, (ok_total + bd_total + td_total) DESC
LIMIT %(limit)s
"""

_RADAR_COLUMNS: list[str] = [
    "event_ts",
    "gateway",
    "payment_rail",
    "issuer_bank_code",
    "event_type",
    "canonical_state",
    "failure_class",
    "ok_count",
    "bd_count",
    "td_count",
    "outbox_id",
]


class ClickHouseQueryResultProtocol(Protocol):
    """Minimal query result object exposing fetched rows."""

    @property
    def result_rows(self) -> Sequence[Sequence[Any]]: ...


class ClickHouseClientProtocol(Protocol):
    """Minimal ClickHouse HTTP client interface decoupling clickhouse-connect in tests."""

    def ping(self) -> bool: ...

    def query(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
    ) -> ClickHouseQueryResultProtocol: ...

    def insert(
        self,
        table: str,
        data: Sequence[Sequence[Any]],
        column_names: Sequence[str] | None = None,
    ) -> Any: ...


def create_clickhouse_client(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    database: str,
) -> Any:
    """Create configured clickhouse-connect HTTP client."""
    return clickhouse_connect.get_client(
        host=host,
        port=port,
        username=username,
        password=password,
        database=database,
    )


class ClickHouseTelemetryRepo:
    """Implements TelemetryReadPort and TelemetrySinkPort strictly off /v1/evaluate hot path."""

    def __init__(self, client: ClickHouseClientProtocol) -> None:
        self._client = client

    def ping(self) -> bool:
        """Check ClickHouse server responsiveness."""
        try:
            return bool(self._client.ping())
        except Exception:
            return False

    def get_bank_radar_summary(
        self,
        *,
        lookback_minutes: int = 60,
        limit: int = 50,
    ) -> tuple[BankRadarRow, ...]:
        """Query OK vs BD vs TD counts per (gateway, rail, issuer) for Live Bank Outage Radar."""
        res = self._client.query(
            _RADAR_SUMMARY_SQL,
            parameters={"lookback_minutes": max(1, lookback_minutes), "limit": max(1, limit)},
        )
        rows: list[BankRadarRow] = []
        for r in res.result_rows:
            ok_c = int(r[3])
            bd_c = int(r[4])
            td_c = int(r[5])
            total = ok_c + bd_c + td_c
            rows.append(
                BankRadarRow(
                    gateway=str(r[0]),
                    payment_rail=str(r[1]),
                    issuer_bank_code=str(r[2]),
                    ok_count=ok_c,
                    bd_count=bd_c,
                    td_count=td_c,
                    total_count=total,
                    td_rate=round(td_c / total, 6) if total > 0 else 0.0,
                    bd_rate=round(bd_c / total, 6) if total > 0 else 0.0,
                )
            )
        return tuple(rows)

    def write_outbox_events(self, events: tuple[OutboxEventRecord, ...]) -> int:
        """Transform domain outbox events into ClickHouse radar telemetry rows."""
        if not events:
            return 0
        now_utc = datetime.now(tz=UTC)
        rows: list[list[Any]] = []
        for ev in events:
            p = ev.payload
            gateway = str(p.get("selected_pg") or p.get("provider") or "UNKNOWN")
            rail = str(p.get("payment_rail") or p.get("payment_method") or "UPI")
            bank = str(p.get("issuer_bank_code") or "UNKNOWN")
            state = str(p.get("new_state") or p.get("status") or ev.event_type)
            fclass = str(p.get("failure_class") or "")
            ok_inc = 1 if state == "CAPTURED" else 0
            bd_inc = 1 if fclass == "BD" or state == "FAILED_BD" else 0
            td_inc = 1 if fclass == "TD" or state == "FAILED_TD" else 0
            rows.append(
                [
                    now_utc,
                    gateway,
                    rail,
                    bank,
                    ev.event_type,
                    state,
                    fclass,
                    ok_inc,
                    bd_inc,
                    td_inc,
                    ev.outbox_id,
                ]
            )
        self._client.insert(
            "paymentproject.payment_radar_events",
            rows,
            column_names=_RADAR_COLUMNS,
        )
        return len(rows)
