"""Port Contract (CQRS Write + DIP): Protocol for transactional OLTP and outbox persistence."""

from __future__ import annotations

from typing import Protocol

from payment_project.domain.models import BankDowntimeEvent


class PaymentPersistencePort(Protocol):
    """Protocol for Phase 4 ACID OLTP writes and domain_outbox_events mutations."""

    def upsert_bank_downtime(self, event: BankDowntimeEvent) -> bool: ...
