"""Port Contract (Adapter + DIP): Protocol for HMAC-verified provider webhook parsers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from payment_project.domain.models import BankDowntimeEvent


class WebhookParserPort(Protocol):
    """Protocol for verifying raw webhook signatures and normalizing provider downtime alerts."""

    def verify_signature(self, headers: Mapping[str, str], raw_body: bytes) -> bool: ...

    def parse_downtime_event(self, raw_body: bytes) -> BankDowntimeEvent | None: ...
