"""Port Contract (CQRS Read + DIP): Protocol for ClickHouse Bank Outage Radar queries."""

from __future__ import annotations

from typing import Protocol


class TelemetryReadPort(Protocol):
    """Protocol for Phase 4 ClickHouse OLAP analytics and Live Bank Outage Radar reads."""

    def ping(self) -> bool: ...
