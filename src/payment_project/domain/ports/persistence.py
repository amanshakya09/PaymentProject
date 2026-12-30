"""Port Contract (CQRS Write + DIP): Protocol for transactional OLTP and outbox persistence."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from payment_project.domain.models import (
    BankDowntimeEvent,
    CanonicalPaymentState,
    CheckoutEvaluationCommand,
    CheckoutEvaluationResult,
    PaymentIntentRecord,
    WebhookProcessingStatus,
    WebhookProvider,
)


class PaymentPersistencePort(Protocol):
    """Protocol for ACID OLTP writes, webhook idempotency locks, and domain outbox events."""

    def record_checkout_evaluation(
        self,
        command: CheckoutEvaluationCommand,
        result: CheckoutEvaluationResult,
    ) -> None: ...

    def claim_webhook_event(
        self,
        *,
        provider: WebhookProvider,
        provider_event_id: str,
        event_type: str,
        payload_sha256: str,
        sig_verified: bool,
    ) -> bool: ...

    def mark_webhook_status(
        self,
        *,
        provider: WebhookProvider,
        provider_event_id: str,
        status: WebhookProcessingStatus,
        payment_intent_id: UUID | None = None,
        failure_class: Literal["BD", "TD"] | None = None,
    ) -> None: ...

    def get_payment_intent(self, payment_intent_id: UUID) -> PaymentIntentRecord | None: ...

    def apply_payment_state_update(
        self,
        *,
        payment_intent_id: UUID,
        new_state: CanonicalPaymentState,
        new_rank: int,
        event_ts: datetime,
        outbox_event_type: str,
        outbox_payload: dict[str, object],
    ) -> bool: ...

    def upsert_bank_downtime(self, event: BankDowntimeEvent) -> bool: ...
