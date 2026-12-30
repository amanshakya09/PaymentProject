"""Port Contracts (DIP + ISP): Exports typing.Protocol boundaries between domain and adapters."""

from payment_project.domain.ports.feature_store import (
    DowntimeFlagPort,
    PgStateStore,
    WebhookDedupPort,
)
from payment_project.domain.ports.inference import (
    AtoScorerPort,
    BinaryRiskScorerPort,
    CodScorerPort,
)
from payment_project.domain.ports.persistence import PaymentPersistencePort
from payment_project.domain.ports.telemetry_read import TelemetryReadPort
from payment_project.domain.ports.webhook_parser import WebhookParserPort

__all__ = [
    "AtoScorerPort",
    "BinaryRiskScorerPort",
    "CodScorerPort",
    "DowntimeFlagPort",
    "PaymentPersistencePort",
    "PgStateStore",
    "TelemetryReadPort",
    "WebhookDedupPort",
    "WebhookParserPort",
]
