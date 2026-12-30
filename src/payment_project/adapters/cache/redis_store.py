"""Adapter Pattern + SRP: Pipelined Redis feature store with <15ms fallback and downtime TTL."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

from redis import Redis
from redis.exceptions import RedisError

from payment_project.domain.models import (
    BankDowntimeEvent,
    BetaPrior,
    CusumConfig,
    CusumState,
    PaymentGateway,
    PaymentOutcome,
    PaymentRail,
    PgStatsSnapshot,
    WebhookProvider,
)
from payment_project.domain.routing.cusum import update_cusum_state

_SR_BUCKET_TTL_SECONDS = 7200  # 2h retention for 1m counters
_CUSUM_TTL_SECONDS = 86400  # 24h breaker state
_SR_WINDOW_MINUTES = 60  # 1h lookback via pipelined HGETALL


class RedisPipelineProtocol(Protocol):
    """Minimal Redis pipeline interface satisfied by redis-py Pipeline and test fakes."""

    def hgetall(self, name: str) -> object: ...

    def hincrby(self, name: str, key: str, amount: int = 1) -> object: ...

    def hset(self, name: str, mapping: Mapping[str, str]) -> object: ...

    def expire(self, name: str, time: int) -> object: ...

    def execute(self) -> list[object]: ...


class RedisClientProtocol(Protocol):
    """Minimal synchronous Redis interface decoupling redis-py transport for unit testing."""

    def pipeline(self, transaction: bool = False) -> Any: ...

    def hgetall(self, name: str) -> Any: ...

    def set(
        self,
        name: str,
        value: str,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> Any: ...

    def delete(self, *names: str) -> Any: ...

    def ping(self) -> Any: ...


def create_redis_client(redis_url: str, *, timeout_ms: int = 15) -> Redis:
    """Construct a low-timeout Redis client protecting the synchronous hot path."""
    timeout_sec = max(timeout_ms, 1) / 1000.0
    return Redis.from_url(
        redis_url,
        decode_responses=True,
        socket_timeout=timeout_sec,
        socket_connect_timeout=timeout_sec,
    )


def _decode_hash(raw: object) -> dict[str, str]:
    """Normalize Redis HGETALL bytes/str dictionary cleanly to str->str."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        ks = k.decode("utf-8") if isinstance(k, bytes) else str(k)
        vs = v.decode("utf-8") if isinstance(v, bytes) else str(v)
        out[ks] = vs
    return out


class RedisFeatureStore:
    """Implements PgStateStore, DowntimeFlagPort, and WebhookDedupPort over Redis/Valkey."""

    def __init__(
        self,
        client: RedisClientProtocol,
        *,
        window_minutes: int = _SR_WINDOW_MINUTES,
        default_downtime_ttl_seconds: int = 1800,
        circuit_cooldown_seconds: float = 5.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client = client
        self._window_minutes = max(1, window_minutes)
        self._default_downtime_ttl = max(60, default_downtime_ttl_seconds)
        self._circuit_cooldown_seconds = max(0.0, circuit_cooldown_seconds)
        self._clock = clock
        self._open_until = 0.0

    def _is_circuit_open(self) -> bool:
        return self._circuit_cooldown_seconds > 0.0 and self._clock() < self._open_until

    def _trip_circuit(self) -> None:
        if self._circuit_cooldown_seconds > 0.0:
            self._open_until = max(self._open_until, self._clock() + self._circuit_cooldown_seconds)

    def _sr_key(
        self,
        pg: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        epoch_min: int,
    ) -> str:
        return f"sr:{pg}:{rail}:{issuer_bank_code.strip().upper()}:{epoch_min}"

    def _cusum_key(self, pg: PaymentGateway, rail: PaymentRail, issuer_bank_code: str) -> str:
        return f"cusum:{pg}:{rail}:{issuer_bank_code.strip().upper()}"

    def _downtime_key(
        self, gateway: PaymentGateway, rail: PaymentRail, issuer_bank_code: str
    ) -> str:
        return f"pg:downtime:{gateway}:{rail}:{issuer_bank_code.strip().upper()}"

    def _dedup_key(self, provider: WebhookProvider, provider_event_id: str) -> str:
        return f"wh:seen:{provider}:{provider_event_id}"

    def ping(self) -> bool:
        """Check Redis liveness cleanly for readiness probes."""
        try:
            ok = bool(self._client.ping())
            if ok:
                self._open_until = 0.0
            return ok
        except RedisError:
            self._trip_circuit()
            return False

    def _parse_corridor_slice(
        self,
        pg: PaymentGateway,
        prior: BetaPrior,
        bucket_results: Sequence[object],
        cusum_raw: object,
    ) -> PgStatsSnapshot:
        """Aggregate pipelined 1m SR buckets and CUSUM hash into PgStatsSnapshot."""
        ok_cnt = 0
        bd_cnt = 0
        td_cnt = 0
        for raw_bucket in bucket_results:
            if not raw_bucket:
                continue
            bucket = raw_bucket if isinstance(raw_bucket, Mapping) else _decode_hash(raw_bucket)
            if not bucket:
                continue
            ok_cnt += int(bucket.get("ok", "0"))
            bd_cnt += int(bucket.get("bd", "0"))
            td_cnt += int(bucket.get("td", "0"))

        cusum_map = _decode_hash(cusum_raw)
        if cusum_map:
            cusum = CusumState(
                mu_0=float(cusum_map.get("mu_0", str(prior.baseline_td_rate))),
                s_pos=float(cusum_map.get("s_pos", "0.0")),
                tripped=cusum_map.get("tripped", "0") == "1",
                cooldown_until=float(cusum_map.get("cooldown_until", "0.0")),
                half_open_ok_streak=int(cusum_map.get("half_open_ok_streak", "0")),
            )
        else:
            cusum = CusumState(mu_0=prior.baseline_td_rate)

        return PgStatsSnapshot(
            pg=pg,
            live_ok=max(0, ok_cnt),
            live_bd=max(0, bd_cnt),
            live_td=max(0, td_cnt),
            cusum=cusum,
        )

    @staticmethod
    def _is_downtime_map_active(raw: object, *, now_epoch: float) -> bool:
        """Evaluate whether a Redis downtime hash represents an active in-window outage."""
        if not raw:
            return False
        data = _decode_hash(raw)
        if not data or data.get("status") != "ACTIVE":
            return False
        start_raw = data.get("window_start_epoch")
        if start_raw and now_epoch < float(start_raw):
            return False
        end_raw = data.get("window_end_epoch")
        return not (end_raw and now_epoch > float(end_raw))

    def get_corridor_batch(
        self,
        pgs: tuple[PaymentGateway, ...],
        rail: PaymentRail,
        issuer_bank_code: str,
        prior: BetaPrior,
        *,
        include_downtime: bool = True,
        now_ts: float | None = None,
    ) -> dict[PaymentGateway, tuple[PgStatsSnapshot, bool]]:
        """Read all candidate PGs (1h SR buckets, CUSUM, and downtime) in 1 Redis pipeline."""
        if self._is_circuit_open():
            return {
                pg: (
                    PgStatsSnapshot(
                        pg=pg,
                        live_ok=0,
                        live_bd=0,
                        live_td=0,
                        cusum=CusumState(mu_0=prior.baseline_td_rate),
                        degraded=True,
                    ),
                    False,
                )
                for pg in pgs
            }

        ts = self._clock() if now_ts is None else now_ts
        now_min = int(ts // 60)
        bank_u = issuer_bank_code.strip().upper()
        win = self._window_minutes

        try:
            pipe = self._client.pipeline(transaction=False)
            for pg in pgs:
                sr_prefix = f"sr:{pg}:{rail}:{bank_u}:"
                for offset in range(win):
                    pipe.hgetall(f"{sr_prefix}{now_min - offset}")
                pipe.hgetall(f"cusum:{pg}:{rail}:{bank_u}")
                if include_downtime:
                    pipe.hgetall(f"pg:downtime:{pg}:{rail}:{bank_u}")
            results = pipe.execute()
        except (RedisError, TimeoutError, OSError):
            self._trip_circuit()
            return {
                pg: (
                    PgStatsSnapshot(
                        pg=pg,
                        live_ok=0,
                        live_bd=0,
                        live_td=0,
                        cusum=CusumState(mu_0=prior.baseline_td_rate),
                        degraded=True,
                    ),
                    False,
                )
                for pg in pgs
            }

        stride = win + (2 if include_downtime else 1)
        out: dict[PaymentGateway, tuple[PgStatsSnapshot, bool]] = {}
        for idx, pg in enumerate(pgs):
            base = idx * stride
            snap = self._parse_corridor_slice(
                pg,
                prior,
                results[base : base + win],
                results[base + win],
            )
            dt_active = (
                self._is_downtime_map_active(results[base + win + 1], now_epoch=ts)
                if include_downtime
                else False
            )
            out[pg] = (snap, dt_active)
        return out

    def get_snapshot(
        self,
        pg: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        prior: BetaPrior,
        *,
        now_ts: float | None = None,
    ) -> PgStatsSnapshot:
        """Read 1h pipelined SR buckets and CUSUM hash; fall back cleanly on Redis timeout."""
        return self.get_corridor_batch(
            (pg,), rail, issuer_bank_code, prior, include_downtime=False, now_ts=now_ts
        )[pg][0]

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
    ) -> PgStatsSnapshot:
        """Increment 1m bucket counter and advance TD-only CUSUM hash atomically via pipeline."""
        prev = self.get_snapshot(pg, rail, issuer_bank_code, prior, now_ts=now_ts)
        next_cusum = update_cusum_state(
            prev.cusum,
            outcome,
            now_ts=now_ts,
            config=cusum_config,
        )
        epoch_min = int(now_ts // 60)
        sr_key = self._sr_key(pg, rail, issuer_bank_code, epoch_min)
        cusum_key = self._cusum_key(pg, rail, issuer_bank_code)
        field = "ok" if outcome == "OK" else ("bd" if outcome == "BD" else "td")

        if self._is_circuit_open():
            return PgStatsSnapshot(
                pg=pg,
                live_ok=prev.live_ok + (1 if outcome == "OK" else 0),
                live_bd=prev.live_bd + (1 if outcome == "BD" else 0),
                live_td=prev.live_td + (1 if outcome == "TD" else 0),
                cusum=next_cusum,
                degraded=True,
            )

        try:
            pipe = self._client.pipeline(transaction=False)
            pipe.hincrby(sr_key, field, 1)
            pipe.expire(sr_key, _SR_BUCKET_TTL_SECONDS)
            pipe.hset(
                cusum_key,
                mapping={
                    "mu_0": f"{next_cusum.mu_0:.6f}",
                    "s_pos": f"{next_cusum.s_pos:.6f}",
                    "tripped": "1" if next_cusum.tripped else "0",
                    "cooldown_until": f"{next_cusum.cooldown_until:.3f}",
                    "half_open_ok_streak": str(next_cusum.half_open_ok_streak),
                },
            )
            pipe.expire(cusum_key, _CUSUM_TTL_SECONDS)
            pipe.execute()
        except (RedisError, TimeoutError, OSError):
            self._trip_circuit()
            return PgStatsSnapshot(
                pg=pg,
                live_ok=prev.live_ok + (1 if outcome == "OK" else 0),
                live_bd=prev.live_bd + (1 if outcome == "BD" else 0),
                live_td=prev.live_td + (1 if outcome == "TD" else 0),
                cusum=next_cusum,
            )

        return PgStatsSnapshot(
            pg=pg,
            live_ok=prev.live_ok + (1 if outcome == "OK" else 0),
            live_bd=prev.live_bd + (1 if outcome == "BD" else 0),
            live_td=prev.live_td + (1 if outcome == "TD" else 0),
            cusum=next_cusum,
        )

    def is_bank_downtime_active(
        self,
        gateway: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        *,
        now: datetime,
    ) -> bool:
        """Check whether ACTIVE official bank downtime flag exists and is still in-window."""
        if self._is_circuit_open():
            return False
        key = self._downtime_key(gateway, rail, issuer_bank_code)
        try:
            raw = self._client.hgetall(key)
        except (RedisError, TimeoutError, OSError):
            self._trip_circuit()
            return False
        return self._is_downtime_map_active(raw, now_epoch=now.timestamp())

    def apply_downtime_event(self, event: BankDowntimeEvent, *, now: datetime) -> None:
        """Update downtime hash with mandatory safety TTL (resolved/cancelled clears flag)."""
        if event.provider not in {"RAZORPAY", "CASHFREE"}:
            return
        gateway: PaymentGateway = event.provider
        rail: PaymentRail = (
            "CARD"
            if event.payment_method == "CARD"
            else ("NETBANKING" if event.payment_method == "NETBANKING" else "UPI")
        )
        key = self._downtime_key(gateway, rail, event.issuer_bank_code)

        if self._is_circuit_open():
            return
        try:
            if event.status in {"RESOLVED", "CANCELLED"}:
                self._client.delete(key)
                return

            if event.window_end is not None:
                rem = math.ceil((event.window_end - now).total_seconds())
                if rem <= 0:
                    self._client.delete(key)
                    return
                ttl = max(60, rem)
            else:
                ttl = self._default_downtime_ttl

            pipe = self._client.pipeline(transaction=False)
            pipe.hset(
                key,
                mapping={
                    "status": event.status,
                    "severity": event.severity,
                    "external_downtime_id": event.external_downtime_id,
                    "window_start_epoch": str(event.window_start.astimezone(UTC).timestamp()),
                    "window_end_epoch": (
                        str(event.window_end.astimezone(UTC).timestamp())
                        if event.window_end is not None
                        else ""
                    ),
                    "provider_updated_at": str(
                        event.provider_updated_at.astimezone(UTC).timestamp()
                    ),
                },
            )
            pipe.expire(key, ttl)
            pipe.execute()
        except (RedisError, TimeoutError, OSError):
            self._trip_circuit()
            return

    def claim_if_unseen(
        self,
        provider: WebhookProvider,
        provider_event_id: str,
        *,
        ttl_seconds: int = 172_800,
    ) -> bool:
        """Claim webhook event ID once via Redis SET NX EX; degrade open to DB UNIQUE check."""
        if self._is_circuit_open():
            return True
        try:
            res = self._client.set(
                self._dedup_key(provider, provider_event_id),
                "1",
                nx=True,
                ex=max(60, ttl_seconds),
            )
            return bool(res)
        except (RedisError, TimeoutError, OSError):
            self._trip_circuit()
            return True
