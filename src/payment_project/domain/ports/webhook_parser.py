"""Port Contract (Adapter + DIP): Protocol for HMAC-verified provider webhook parsers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from payment_project.domain.models import ParsedWebhook, WebhookProvider


class WebhookParserPort(Protocol):
    """Protocol verifying raw webhook HMAC signatures and normalizing provider payloads."""

    @property
    def provider(self) -> WebhookProvider: ...

    def verify_signature(self, headers: Mapping[str, str], raw_body: bytes) -> bool: ...

    def parse_webhook(self, headers: Mapping[str, str], raw_body: bytes) -> ParsedWebhook: ...
