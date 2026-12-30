"""Port Contract (DIP + ISP): Online PG state store, downtime flag, and dedup Protocols."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from payment_project.domain.models import (
    BankDowntimeEvent,
    BetaPrior,
    CusumConfig,
    PaymentGateway,
    PaymentOutcome,
    PaymentRail,
    PgStatsSnapshot,
    WebhookProvider,
)


class PgStateStore(Protocol):
    """Protocol implemented by Redis feature store (runtime) and in-memory fakes (tests)."""

    def get_snapshot(
        self,
        pg: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        prior: BetaPrior,
        *,
        now_ts: float | None = None,
    ) -> PgStatsSnapshot: ...

    def record_outcome(
        self,
        pg: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        outcome: PaymentOutcome,
        prior: BetaPrior,
        *,
        now_ts: float,
        cusum_config: CusumConfig,
    ) -> PgStatsSnapshot: ...


@runtime_checkable
class BatchCorridorPort(Protocol):
    """Optional single-pipeline corridor + downtime reader eliminating N+1 Redis roundtrips."""

    def get_corridor_batch(
        self,
        pgs: tuple[PaymentGateway, ...],
        rail: PaymentRail,
        issuer_bank_code: str,
        prior: BetaPrior,
        *,
        include_downtime: bool = True,
        now_ts: float | None = None,
    ) -> dict[PaymentGateway, tuple[PgStatsSnapshot, bool]]: ...


class DowntimeFlagPort(Protocol):
    """Protocol for reading and updating active official bank downtime flags."""

    def is_bank_downtime_active(
        self,
        gateway: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        *,
        now: datetime,
    ) -> bool: ...

    def apply_downtime_event(self, event: BankDowntimeEvent, *, now: datetime) -> None: ...


class WebhookDedupPort(Protocol):
    """Protocol for Redis fast-path webhook duplicate suppression (SET NX EX)."""

    def claim_if_unseen(
        self,
        provider: WebhookProvider,
        provider_event_id: str,
        *,
        ttl_seconds: int = 172_800,
    ) -> bool: ...
