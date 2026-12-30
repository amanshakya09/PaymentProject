"""Outbox Worker (Transactional Outbox + DIP): Relays pending OLTP events to OLAP sink."""

from __future__ import annotations

from collections.abc import Sequence

from payment_project.domain.models import OutboxEventRecord
from payment_project.domain.ports.persistence import OutboxRelayPort
from payment_project.domain.ports.telemetry_read import TelemetrySinkPort


class OutboxRelayService:
    """Claims SKIP LOCKED outbox batches and writes them reliably into ClickHouse."""

    def __init__(
        self,
        outbox_store: OutboxRelayPort,
        telemetry_sink: TelemetrySinkPort,
        *,
        batch_size: int = 100,
        max_attempts: int = 5,
    ) -> None:
        self._outbox = outbox_store
        self._sink = telemetry_sink
        self._batch_size = max(1, batch_size)
        self._max_attempts = max(1, max_attempts)

    def run_once(self) -> int:
        """Process a single outbox batch with poison-pill isolation; returns relayed count."""
        events = self._outbox.claim_pending_outbox(self._batch_size)
        if not events:
            return 0
        try:
            written = self._sink.write_outbox_events(events)
        except Exception as exc:
            if len(events) == 1:
                self._outbox.mark_outbox_retry(
                    events[0].outbox_id,
                    error=str(exc)[:500],
                    max_attempts=self._max_attempts,
                )
                return 0
            return self._isolate_poison_pills(events)

        self._outbox.mark_outbox_relayed(tuple(ev.outbox_id for ev in events))
        return written

    def _isolate_poison_pills(self, events: Sequence[OutboxEventRecord]) -> int:
        """Replay a failed batch per row so one malformed event never blocks healthy siblings."""
        relayed_ids: list[int] = []
        written_total = 0
        for ev in events:
            try:
                written_total += self._sink.write_outbox_events((ev,))
                relayed_ids.append(ev.outbox_id)
            except Exception as item_exc:
                self._outbox.mark_outbox_retry(
                    ev.outbox_id,
                    error=str(item_exc)[:500],
                    max_attempts=self._max_attempts,
                )
        if relayed_ids:
            self._outbox.mark_outbox_relayed(tuple(relayed_ids))
        return written_total
