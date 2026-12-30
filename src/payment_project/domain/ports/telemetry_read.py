"""Port Contract (CQRS Read + DIP): Protocols for ClickHouse Radar queries and outbox sinks."""

from __future__ import annotations

from typing import Protocol

from payment_project.domain.models import BankRadarRow, OutboxEventRecord


class TelemetryReadPort(Protocol):
    """Protocol for ClickHouse OLAP analytics and Live Bank Outage Radar reads."""

    def ping(self) -> bool: ...

    def get_bank_radar_summary(
        self,
        *,
        lookback_minutes: int = 60,
        limit: int = 50,
    ) -> tuple[BankRadarRow, ...]: ...


class TelemetrySinkPort(Protocol):
    """Protocol for writing relayed domain outbox events into OLAP storage."""

    def write_outbox_events(self, events: tuple[OutboxEventRecord, ...]) -> int: ...
