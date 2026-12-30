"""Use Case + DIP + SRP: Signature check, idempotent FSM transition, outbox, and CUSUM feed."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Literal

from payment_project.domain.models import (
    CusumConfig,
    RescueRecommendation,
    WebhookIngestionResult,
)
from payment_project.domain.payments import attempt_payment_transition, recommend_failure_rescue
from payment_project.domain.ports.feature_store import (
    DowntimeFlagPort,
    PgStateStore,
    WebhookDedupPort,
)
from payment_project.domain.ports.persistence import PaymentPersistencePort
from payment_project.domain.ports.webhook_parser import WebhookParserPort
from payment_project.domain.routing import NpciPriorStore


class IngestWebhookUseCase:
    """Idempotently ingests verified PG payment and official bank downtime webhooks."""

    def __init__(
        self,
        parser: WebhookParserPort,
        persistence: PaymentPersistencePort,
        pg_state_store: PgStateStore,
        downtime_flags: DowntimeFlagPort,
        prior_store: NpciPriorStore,
        *,
        cusum_config: CusumConfig | None = None,
        dedup_cache: WebhookDedupPort | None = None,
    ) -> None:
        self._parser = parser
        self._persistence = persistence
        self._pg_state_store = pg_state_store
        self._downtime_flags = downtime_flags
        self._prior_store = prior_store
        self._cusum_config = cusum_config or CusumConfig()
        self._dedup_cache = dedup_cache

    def ingest(
        self,
        headers: Mapping[str, str],
        raw_body: bytes,
        *,
        now: datetime | None = None,
    ) -> WebhookIngestionResult:
        """Verify HMAC signature, deduplicate, apply monotonic FSM/downtime, and update CUSUM."""
        utc_now = now or datetime.now(tz=UTC)
        body_hash = hashlib.sha256(raw_body).hexdigest()

        if not self._parser.verify_signature(headers, raw_body):
            quarantine_id = f"invalid_sig:{body_hash[:24]}"
            if self._persistence.claim_webhook_event(
                provider=self._parser.provider,
                provider_event_id=quarantine_id,
                event_type="INVALID_SIGNATURE",
                payload_sha256=body_hash,
                sig_verified=False,
            ):
                self._persistence.mark_webhook_status(
                    provider=self._parser.provider,
                    provider_event_id=quarantine_id,
                    status="QUARANTINED_INVALID_SIG",
                )
            return WebhookIngestionResult(
                status="invalid_signature",
                provider_event_id=quarantine_id,
            )

        parsed = self._parser.parse_webhook(headers, raw_body)

        if self._dedup_cache is not None and not self._dedup_cache.claim_if_unseen(
            parsed.provider, parsed.provider_event_id
        ):
            return WebhookIngestionResult(
                status="duplicate",
                provider_event_id=parsed.provider_event_id,
            )

        if not self._persistence.claim_webhook_event(
            provider=parsed.provider,
            provider_event_id=parsed.provider_event_id,
            event_type=parsed.event_type,
            payload_sha256=parsed.payload_sha256,
            sig_verified=True,
        ):
            return WebhookIngestionResult(
                status="duplicate",
                provider_event_id=parsed.provider_event_id,
            )

        if parsed.kind == "IGNORED":
            self._persistence.mark_webhook_status(
                provider=parsed.provider,
                provider_event_id=parsed.provider_event_id,
                status="IGNORED_EVENT",
            )
            return WebhookIngestionResult(
                status="ignored_event",
                provider_event_id=parsed.provider_event_id,
            )

        if parsed.kind == "BANK_DOWNTIME":
            applied_count = 0
            for dt_event in parsed.downtime_events:
                if self._persistence.upsert_bank_downtime(dt_event):
                    self._downtime_flags.apply_downtime_event(dt_event, now=utc_now)
                    applied_count += 1
            if applied_count == 0:
                self._persistence.mark_webhook_status(
                    provider=parsed.provider,
                    provider_event_id=parsed.provider_event_id,
                    status="IGNORED_STALE",
                )
                return WebhookIngestionResult(
                    status="ignored_stale",
                    provider_event_id=parsed.provider_event_id,
                    downtime_events_applied=0,
                )
            self._persistence.mark_webhook_status(
                provider=parsed.provider,
                provider_event_id=parsed.provider_event_id,
                status="PROCESSED",
            )
            return WebhookIngestionResult(
                status="accepted",
                provider_event_id=parsed.provider_event_id,
                downtime_events_applied=applied_count,
            )

        pay_ev = parsed.payment_event
        if pay_ev is None or pay_ev.payment_intent_id is None:
            self._persistence.mark_webhook_status(
                provider=parsed.provider,
                provider_event_id=parsed.provider_event_id,
                status="IGNORED_EVENT",
            )
            return WebhookIngestionResult(
                status="ignored_event",
                provider_event_id=parsed.provider_event_id,
            )

        intent = self._persistence.get_payment_intent(pay_ev.payment_intent_id)
        if intent is None:
            self._persistence.mark_webhook_status(
                provider=parsed.provider,
                provider_event_id=parsed.provider_event_id,
                status="IGNORED_EVENT",
                payment_intent_id=pay_ev.payment_intent_id,
            )
            return WebhookIngestionResult(
                status="ignored_event",
                provider_event_id=parsed.provider_event_id,
            )

        failure_class: Literal["BD", "TD"] | None = (
            pay_ev.outcome if pay_ev.outcome in {"BD", "TD"} else None
        )
        transition = attempt_payment_transition(intent.canonical_state, pay_ev.target_state)
        if not transition.applied:
            self._persistence.mark_webhook_status(
                provider=parsed.provider,
                provider_event_id=parsed.provider_event_id,
                status="IGNORED_STALE",
                payment_intent_id=intent.payment_intent_id,
                failure_class=failure_class,
            )
            return WebhookIngestionResult(
                status="ignored_stale",
                provider_event_id=parsed.provider_event_id,
                applied_state=intent.canonical_state,
            )

        db_applied = self._persistence.apply_payment_state_update(
            payment_intent_id=intent.payment_intent_id,
            new_state=transition.new_state,
            new_rank=transition.new_rank,
            event_ts=pay_ev.provider_event_ts,
            outbox_event_type="PAYMENT_STATE_UPDATED",
            outbox_payload={
                "payment_intent_id": str(intent.payment_intent_id),
                "provider": parsed.provider,
                "previous_state": transition.previous_state,
                "new_state": transition.new_state,
                "failure_class": failure_class,
                "payment_rail": pay_ev.payment_rail,
                "issuer_bank_code": pay_ev.issuer_bank_code,
            },
        )
        if not db_applied:
            self._persistence.mark_webhook_status(
                provider=parsed.provider,
                provider_event_id=parsed.provider_event_id,
                status="IGNORED_STALE",
                payment_intent_id=intent.payment_intent_id,
                failure_class=failure_class,
            )
            return WebhookIngestionResult(
                status="ignored_stale",
                provider_event_id=parsed.provider_event_id,
                applied_state=intent.canonical_state,
            )

        self._persistence.mark_webhook_status(
            provider=parsed.provider,
            provider_event_id=parsed.provider_event_id,
            status="PROCESSED",
            payment_intent_id=intent.payment_intent_id,
            failure_class=failure_class,
        )

        # Feed CUSUM & PG counters strictly post-commit and never on stale/regressing webhooks.
        if pay_ev.outcome is not None and intent.selected_pg is not None:
            prior = self._prior_store.get_prior(pay_ev.issuer_bank_code)
            self._pg_state_store.record_outcome(
                intent.selected_pg,
                pay_ev.payment_rail,
                pay_ev.issuer_bank_code,
                pay_ev.outcome,
                prior,
                now_ts=pay_ev.provider_event_ts.timestamp(),
                cusum_config=self._cusum_config,
            )

        rescue: RescueRecommendation | None = None
        if transition.new_state in {"FAILED_BD", "FAILED_TD", "EXPIRED"}:
            rescue = recommend_failure_rescue(
                transition.new_state,
                otp_started=(intent.canonical_state in {"PENDING_2FA", "AUTHORIZED"}),
                has_alternate_pg=True,
            )

        return WebhookIngestionResult(
            status="accepted",
            provider_event_id=parsed.provider_event_id,
            applied_state=transition.new_state,
            rescue=rescue,
        )
