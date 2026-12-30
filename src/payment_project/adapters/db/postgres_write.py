"""Adapter Pattern + SRP: PostgreSQL ACID OLTP repository, webhook lock, and SKIP LOCKED outbox."""

from __future__ import annotations

import json
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from psycopg_pool import ConnectionPool

from payment_project.domain.models import (
    BankDowntimeEvent,
    CanonicalPaymentState,
    CheckoutEvaluationCommand,
    CheckoutEvaluationResult,
    EvalPaymentRail,
    OutboxEventRecord,
    PaymentGateway,
    PaymentIntentRecord,
    WebhookProcessingStatus,
    WebhookProvider,
)
from payment_project.domain.payments import STATE_RANKS

_INSERT_INTENT_SQL = """
INSERT INTO payment_intents (
    payment_intent_id, merchant_id, idempotency_key, order_hash, account_hash,
    device_hash, ip_subnet, payment_rail, bin6, issuer_bank_code, pincode_prefix,
    amount_paise, currency, selected_pg, canonical_state, state_rank
) VALUES (
    %(payment_intent_id)s, %(merchant_id)s, %(idempotency_key)s, %(order_hash)s, %(account_hash)s,
    %(device_hash)s, %(ip_subnet)s, %(payment_rail)s, %(bin6)s, %(issuer_bank_code)s,
    %(pincode_prefix)s, %(amount_paise)s, 'INR', %(selected_pg)s,
    %(canonical_state)s, %(state_rank)s
)
ON CONFLICT (merchant_id, idempotency_key) DO NOTHING
"""

_INSERT_DECISION_SQL = """
INSERT INTO routing_decisions (
    decision_id, payment_intent_id, selected_pg, candidate_pgs, pillar1_scores,
    pillar2_decision, pillar2_score, pillar2_rule_hits, pillar3_decision, pillar3_score,
    degraded_mode_flags, model_versions, latency_ms
) VALUES (
    %(decision_id)s, %(payment_intent_id)s, %(selected_pg)s, %(candidate_pgs)s,
    %(pillar1_scores)s::jsonb, %(pillar2_decision)s, %(pillar2_score)s, %(pillar2_rule_hits)s,
    %(pillar3_decision)s, %(pillar3_score)s, %(degraded_mode_flags)s,
    %(model_versions)s::jsonb, %(latency_ms)s
)
"""

_CLAIM_WEBHOOK_SQL = """
INSERT INTO webhook_events (
    provider, provider_event_id, event_type, payload_sha256, sig_verified, processing_status
) VALUES (
    %(provider)s, %(provider_event_id)s, %(event_type)s, %(payload_sha256)s,
    %(sig_verified)s, 'RECEIVED'
)
ON CONFLICT (provider, provider_event_id) DO NOTHING
RETURNING id
"""

_UPDATE_WEBHOOK_STATUS_SQL = """
UPDATE webhook_events
SET processing_status = %(status)s,
    payment_intent_id = COALESCE(%(payment_intent_id)s, payment_intent_id),
    failure_class = COALESCE(%(failure_class)s, failure_class),
    processed_at = NOW()
WHERE provider = %(provider)s AND provider_event_id = %(provider_event_id)s
"""

_SELECT_INTENT_SQL = """
SELECT payment_intent_id, merchant_id, idempotency_key, order_hash, account_hash,
       payment_rail, issuer_bank_code, amount_paise, selected_pg,
       canonical_state, state_rank, last_event_at
FROM payment_intents
WHERE payment_intent_id = %(payment_intent_id)s
FOR UPDATE
"""

_UPDATE_INTENT_MONOTONIC_SQL = """
UPDATE payment_intents
SET canonical_state = %(new_state)s,
    state_rank = %(new_rank)s,
    last_event_at = %(event_ts)s,
    updated_at = NOW()
WHERE payment_intent_id = %(payment_intent_id)s
  AND state_rank < %(new_rank)s
RETURNING payment_intent_id
"""

_UPSERT_DOWNTIME_SQL = """
INSERT INTO bank_downtime_events (
    provider, external_downtime_id, status, severity, payment_method,
    issuer_bank_code, window_start, window_end, provider_updated_at
) VALUES (
    %(provider)s, %(external_downtime_id)s, %(status)s, %(severity)s, %(payment_method)s,
    %(issuer_bank_code)s, %(window_start)s, %(window_end)s, %(provider_updated_at)s
)
ON CONFLICT (provider, external_downtime_id, payment_method, issuer_bank_code)
DO UPDATE SET
    status = EXCLUDED.status,
    severity = EXCLUDED.severity,
    window_start = EXCLUDED.window_start,
    window_end = EXCLUDED.window_end,
    provider_updated_at = EXCLUDED.provider_updated_at,
    updated_at = NOW()
WHERE bank_downtime_events.provider_updated_at < EXCLUDED.provider_updated_at
RETURNING external_downtime_id
"""

_INSERT_OUTBOX_SQL = """
INSERT INTO domain_outbox_events (aggregate_type, aggregate_id, event_type, payload)
VALUES (%(aggregate_type)s, %(aggregate_id)s, %(event_type)s, %(payload)s::jsonb)
"""

_CLAIM_OUTBOX_SQL = """
UPDATE domain_outbox_events
SET available_at = NOW() + INTERVAL '30 seconds'
WHERE outbox_id IN (
    SELECT outbox_id
    FROM domain_outbox_events
    WHERE status = 'PENDING' AND available_at <= NOW()
    ORDER BY available_at, outbox_id
    LIMIT %(limit)s
    FOR UPDATE SKIP LOCKED
)
RETURNING outbox_id, aggregate_type, aggregate_id, event_type,
          payload, retry_count, last_error, dead_lettered_at
"""

_MARK_OUTBOX_RELAYED_SQL = """
UPDATE domain_outbox_events
SET status = 'RELAYED', relayed_at = NOW(), last_error = NULL
WHERE outbox_id = ANY(%(ids)s)
"""

_MARK_OUTBOX_RETRY_SQL = """
UPDATE domain_outbox_events
SET retry_count = retry_count + 1,
    last_error = %(last_error)s,
    status = CASE WHEN retry_count + 1 >= %(max_attempts)s THEN 'DEAD_LETTER' ELSE 'PENDING' END,
    dead_lettered_at = CASE
        WHEN retry_count + 1 >= %(max_attempts)s THEN NOW()
        ELSE dead_lettered_at
    END,
    available_at = NOW() + make_interval(secs => LEAST(300, POWER(2, retry_count + 1)::INTEGER))
WHERE outbox_id = %(outbox_id)s
"""


class SqlCursorProtocol(Protocol):
    """Minimal DB cursor interface for parameterized PostgreSQL execution."""

    def fetchone(self) -> tuple[Any, ...] | None: ...

    def fetchall(self) -> list[tuple[Any, ...]]: ...


class SqlConnectionProtocol(Protocol):
    """Minimal transactional DB connection interface matching psycopg.Connection."""

    def execute(self, query: Any, params: Any = None) -> SqlCursorProtocol: ...

    def transaction(self) -> AbstractContextManager[Any]: ...


class SqlPoolProtocol(Protocol):
    """Minimal connection pool interface matching psycopg_pool.ConnectionPool."""

    def connection(self) -> AbstractContextManager[SqlConnectionProtocol]: ...


def create_postgres_pool(dsn: str) -> ConnectionPool[Any]:
    """Build a bounded psycopg3 connection pool for production OLTP workers."""
    return ConnectionPool(conninfo=dsn, min_size=2, max_size=12, open=True)


_GATEWAY_BY_NAME: dict[str, PaymentGateway] = {
    "RAZORPAY": "RAZORPAY",
    "CASHFREE": "CASHFREE",
    "PAYU": "PAYU",
}
_RAIL_BY_NAME: dict[str, EvalPaymentRail] = {
    "UPI": "UPI",
    "CARD": "CARD",
    "NETBANKING": "NETBANKING",
    "COD": "COD",
}
_STATE_BY_NAME: dict[str, CanonicalPaymentState] = {state: state for state in STATE_RANKS}


def _to_gateway(raw: object) -> PaymentGateway | None:
    return _GATEWAY_BY_NAME.get(str(raw))


def _to_eval_rail(raw: object) -> EvalPaymentRail:
    return _RAIL_BY_NAME.get(str(raw), "UPI")


def _to_state(raw: object) -> CanonicalPaymentState:
    return _STATE_BY_NAME.get(str(raw), "CREATED")


class PostgresPaymentRepository:
    """Implements PaymentPersistencePort and OutboxRelayPort via ACID PostgreSQL."""

    def __init__(self, pool: SqlPoolProtocol) -> None:
        self._pool = pool

    def ping(self) -> bool:
        """Verify PostgreSQL connectivity for readiness checks."""
        try:
            with self._pool.connection() as conn:
                row = conn.execute("SELECT 1").fetchone()
                return row is not None and row[0] == 1
        except Exception:
            return False

    def record_checkout_evaluation(
        self,
        command: CheckoutEvaluationCommand,
        result: CheckoutEvaluationResult,
    ) -> None:
        """Persist payment intent, decision trace, and evaluation outbox in one ACID tx."""
        state: CanonicalPaymentState = "ROUTED" if result.routing is not None else "CREATED"
        selected_pg = result.routing.selected_pg if result.routing is not None else None
        p1_scores = (
            [d.model_dump() for d in result.routing.pg_details]
            if result.routing is not None
            else []
        )
        p2_dec = result.ato_guard.action if result.ato_guard is not None else "NOT_APPLICABLE"
        p2_score = result.ato_guard.risk_score if result.ato_guard is not None else None
        p2_hits = list(result.ato_guard.rule_hits) if result.ato_guard is not None else []
        outbox_payload = {
            "payment_intent_id": str(result.payment_intent_id),
            "decision_id": str(result.decision_id),
            "selected_pg": selected_pg,
            "payment_rail": command.payment_rail,
            "issuer_bank_code": command.issuer_bank_code,
        }

        with self._pool.connection() as conn, conn.transaction():
            conn.execute(
                _INSERT_INTENT_SQL,
                {
                    "payment_intent_id": str(result.payment_intent_id),
                    "merchant_id": command.merchant_id,
                    "idempotency_key": command.idempotency_key,
                    "order_hash": command.order_hash,
                    "account_hash": command.account_hash,
                    "device_hash": command.device_hash,
                    "ip_subnet": command.ip_subnet,
                    "payment_rail": command.payment_rail,
                    "bin6": command.bin6,
                    "issuer_bank_code": command.issuer_bank_code,
                    "pincode_prefix": command.pincode_prefix,
                    "amount_paise": command.amount_paise,
                    "selected_pg": selected_pg,
                    "canonical_state": state,
                    "state_rank": STATE_RANKS[state],
                },
            )
            conn.execute(
                _INSERT_DECISION_SQL,
                {
                    "decision_id": str(result.decision_id),
                    "payment_intent_id": str(result.payment_intent_id),
                    "selected_pg": selected_pg,
                    "candidate_pgs": list(command.candidate_pgs),
                    "pillar1_scores": json.dumps(p1_scores),
                    "pillar2_decision": p2_dec,
                    "pillar2_score": p2_score,
                    "pillar2_rule_hits": p2_hits,
                    "pillar3_decision": result.cod_gatekeeper.action,
                    "pillar3_score": result.cod_gatekeeper.rto_probability,
                    "degraded_mode_flags": list(result.degraded_mode_flags),
                    "model_versions": json.dumps(result.model_versions),
                    "latency_ms": result.latency_ms,
                },
            )
            conn.execute(
                _INSERT_OUTBOX_SQL,
                {
                    "aggregate_type": "PAYMENT_INTENT",
                    "aggregate_id": str(result.payment_intent_id),
                    "event_type": "EVALUATION_RECORDED",
                    "payload": json.dumps(outbox_payload),
                },
            )

    def claim_webhook_event(
        self,
        *,
        provider: WebhookProvider,
        provider_event_id: str,
        event_type: str,
        payload_sha256: str,
        sig_verified: bool,
    ) -> bool:
        """Insert idempotent webhook log row; return False on duplicate provider_event_id."""
        with self._pool.connection() as conn, conn.transaction():
            row = conn.execute(
                _CLAIM_WEBHOOK_SQL,
                {
                    "provider": provider,
                    "provider_event_id": provider_event_id,
                    "event_type": event_type,
                    "payload_sha256": payload_sha256,
                    "sig_verified": sig_verified,
                },
            ).fetchone()
            return row is not None

    def mark_webhook_status(
        self,
        *,
        provider: WebhookProvider,
        provider_event_id: str,
        status: WebhookProcessingStatus,
        payment_intent_id: UUID | None = None,
        failure_class: Literal["BD", "TD"] | None = None,
    ) -> None:
        """Persist final webhook disposition cleanly."""
        with self._pool.connection() as conn, conn.transaction():
            conn.execute(
                _UPDATE_WEBHOOK_STATUS_SQL,
                {
                    "provider": provider,
                    "provider_event_id": provider_event_id,
                    "status": status,
                    "payment_intent_id": (
                        str(payment_intent_id) if payment_intent_id is not None else None
                    ),
                    "failure_class": failure_class,
                },
            )

    def get_payment_intent(self, payment_intent_id: UUID) -> PaymentIntentRecord | None:
        """Fetch canonical payment intent record by UUID."""
        with self._pool.connection() as conn, conn.transaction():
            row = conn.execute(
                _SELECT_INTENT_SQL,
                {"payment_intent_id": str(payment_intent_id)},
            ).fetchone()
            if row is None:
                return None
            return PaymentIntentRecord(
                payment_intent_id=(row[0] if isinstance(row[0], UUID) else UUID(str(row[0]))),
                merchant_id=str(row[1]),
                idempotency_key=str(row[2]),
                order_hash=str(row[3]),
                account_hash=str(row[4]),
                payment_rail=_to_eval_rail(row[5]),
                issuer_bank_code=str(row[6]),
                amount_paise=int(row[7]),
                selected_pg=_to_gateway(row[8]),
                canonical_state=_to_state(row[9]),
                state_rank=int(row[10]),
                last_event_at=row[11],
            )

    def apply_payment_state_update(
        self,
        *,
        payment_intent_id: UUID,
        new_state: CanonicalPaymentState,
        new_rank: int,
        event_ts: datetime,
        outbox_event_type: str,
        outbox_payload: dict[str, object],
    ) -> bool:
        """Advance state atomically and append outbox event when monotonic rank increases."""
        with self._pool.connection() as conn, conn.transaction():
            updated = conn.execute(
                _UPDATE_INTENT_MONOTONIC_SQL,
                {
                    "payment_intent_id": str(payment_intent_id),
                    "new_state": new_state,
                    "new_rank": new_rank,
                    "event_ts": event_ts,
                },
            ).fetchone()
            if updated is None:
                return False
            conn.execute(
                _INSERT_OUTBOX_SQL,
                {
                    "aggregate_type": "PAYMENT_INTENT",
                    "aggregate_id": str(payment_intent_id),
                    "event_type": outbox_event_type,
                    "payload": json.dumps(outbox_payload),
                },
            )
            return True

    def upsert_bank_downtime(self, event: BankDowntimeEvent) -> bool:
        """Upsert official downtime event under monotonic timestamp guard + outbox write."""
        outbox_payload = {
            "provider": event.provider,
            "external_downtime_id": event.external_downtime_id,
            "status": event.status,
            "severity": event.severity,
            "payment_method": event.payment_method,
            "issuer_bank_code": event.issuer_bank_code,
        }
        with self._pool.connection() as conn, conn.transaction():
            updated = conn.execute(
                _UPSERT_DOWNTIME_SQL,
                {
                    "provider": event.provider,
                    "external_downtime_id": event.external_downtime_id,
                    "status": event.status,
                    "severity": event.severity,
                    "payment_method": event.payment_method,
                    "issuer_bank_code": event.issuer_bank_code,
                    "window_start": event.window_start,
                    "window_end": event.window_end,
                    "provider_updated_at": event.provider_updated_at,
                },
            ).fetchone()
            if updated is None:
                return False
            conn.execute(
                _INSERT_OUTBOX_SQL,
                {
                    "aggregate_type": "BANK_DOWNTIME",
                    "aggregate_id": f"{event.provider}:{event.external_downtime_id}",
                    "event_type": "BANK_DOWNTIME_UPDATED",
                    "payload": json.dumps(outbox_payload),
                },
            )
            return True

    def claim_pending_outbox(self, limit: int) -> tuple[OutboxEventRecord, ...]:
        """Claim a batch of pending domain outbox events via atomic SKIP LOCKED lease."""
        with self._pool.connection() as conn, conn.transaction():
            rows = conn.execute(_CLAIM_OUTBOX_SQL, {"limit": max(1, limit)}).fetchall()
            out: list[OutboxEventRecord] = []
            for row in rows:
                payload = (
                    row[4]
                    if isinstance(row[4], dict)
                    else json.loads(str(row[4]))
                    if row[4] is not None
                    else {}
                )
                out.append(
                    OutboxEventRecord(
                        outbox_id=int(row[0]),
                        aggregate_type=str(row[1]),
                        aggregate_id=str(row[2]),
                        event_type=str(row[3]),
                        payload={str(k): v for k, v in payload.items()},
                        retry_count=int(row[5]),
                        last_error=str(row[6]) if row[6] is not None else None,
                        dead_lettered_at=row[7],
                    )
                )
            return tuple(out)

    def mark_outbox_relayed(self, outbox_ids: tuple[int, ...]) -> None:
        """Mark claimed outbox rows as successfully relayed to ClickHouse."""
        if not outbox_ids:
            return
        with self._pool.connection() as conn, conn.transaction():
            conn.execute(_MARK_OUTBOX_RELAYED_SQL, {"ids": list(outbox_ids)})

    def mark_outbox_retry(self, outbox_id: int, *, error: str, max_attempts: int) -> None:
        """Increment retry_count with error context or dead-letter on max_attempts."""
        with self._pool.connection() as conn, conn.transaction():
            conn.execute(
                _MARK_OUTBOX_RETRY_SQL,
                {
                    "outbox_id": outbox_id,
                    "last_error": error[:500],
                    "max_attempts": max(1, max_attempts),
                },
            )
