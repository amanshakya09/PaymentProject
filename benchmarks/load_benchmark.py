"""Concurrent Load & Chaos Benchmark Runner for POST /v1/evaluate (<35ms p99 target)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import subprocess
import time
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict

_BANKS: tuple[str, ...] = ("SBI", "HDFC", "ICICI", "AXIS", "KOTAK")
_PINCODES: tuple[str, ...] = ("560", "400", "110", "500", "600")
_MIX_PATTERN: tuple[str, ...] = (
    "UPI",
    "UPI",
    "UPI",
    "UPI",
    "UPI",
    "CARD",
    "CARD",
    "CARD",
    "COD",
    "COD",
)


class ConcurrencyLevelResult(BaseModel):
    """Latency, throughput, and status metrics for one concurrency tier or chaos pass."""

    model_config = ConfigDict(frozen=True)

    label: str
    concurrency: int
    total_requests: int
    duration_sec: float
    rps: float
    status_counts: dict[int, int]
    error_count: int
    error_rate_pct: float
    degraded_count: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    mean_ms: float
    max_ms: float
    server_p50_ms: float
    server_p95_ms: float
    server_p99_ms: float


class BenchmarkReport(BaseModel):
    """Full Phase 5 load & chaos benchmark output across concurrency tiers."""

    model_config = ConfigDict(frozen=True)

    base_url: str
    warmup_requests: int
    traffic_mix: str
    environment_note: str
    tiers: tuple[ConcurrencyLevelResult, ...]
    chaos_tier: ConcurrencyLevelResult | None = None


@dataclass(frozen=True, slots=True)
class _Sample:
    status_code: int
    client_ms: float
    server_ms: float | None
    degraded: bool


def _percentile(sorted_values: Sequence[float], pct: float) -> float:
    """Linear-interpolated percentile helper preserving exact tail fidelity without NumPy."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = math.floor(rank)
    hi = min(len(sorted_values) - 1, lo + 1)
    frac = rank - lo
    return float(sorted_values[lo] + frac * (sorted_values[hi] - sorted_values[lo]))


def build_realistic_payload(index: int, *, run_tag: str) -> dict[str, object]:
    """Generate a unique non-custodial checkout request across 50% UPI / 30% Card / 20% COD."""
    rail = _MIX_PATTERN[index % len(_MIX_PATTERN)]
    bank = _BANKS[index % len(_BANKS)]
    pincode = _PINCODES[index % len(_PINCODES)]
    uid = f"{run_tag}_{index}"

    payload: dict[str, object] = {
        "merchant_id": "m_bench_india",
        "idempotency_key": f"bench_{uid}",
        "order_hash": hashlib.sha256(f"ord_{uid}".encode()).hexdigest(),
        "account_hash": hashlib.sha256(f"acc_{uid}".encode()).hexdigest(),
        "device_hash": hashlib.sha256(f"dev_{uid}".encode()).hexdigest(),
        "ip_subnet": f"198.51.{(index % 200) + 1}.0/24",
        "payment_rail": rail,
        "allow_cod_option": rail == "COD",
        "issuer_bank_code": "COD" if rail == "COD" else bank,
        "pincode_prefix": pincode,
        "amount_paise": 150_000 + (index % 5) * 50_000,
        "currency": "INR",
        "candidate_pgs": ["RAZORPAY", "CASHFREE", "PAYU"],
    }
    if rail == "UPI":
        payload["ato_signals"] = {
            "hour_of_day": (9 + index) % 24,
            "tx_type": "TRANSFER" if index % 2 == 0 else "CASH_OUT",
            "amount_inr": 1500.0 + (index % 7) * 300.0,
            "orig_tx_cnt_1h": 1,
            "orig_tx_cnt_24h": 2,
            "orig_unique_dest_24h": 1,
            "device_tx_cnt_10m": 1,
            "device_unique_accts_24h": 1,
        }
    elif rail == "CARD":
        payload["bin6"] = "411111"
    else:
        payload["cod_context"] = {
            "order_hour": (10 + index) % 24,
            "is_weekend": index % 7 >= 5,
            "account_tenure_days": 120 + (index % 240),
            "order_value_paise": 150_000 + (index % 5) * 50_000,
            "city_tier": "Tier 1" if index % 2 == 0 else "Tier 2",
            "promised_delivery_days_max": 2 if index % 2 == 0 else 4,
            "cust_prior_orders_cnt": 2,
            "cust_prior_prepaid_share": 0.5,
        }
    return payload


async def _send_one(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    index: int,
    run_tag: str,
) -> _Sample:
    """Issue a single POST /v1/evaluate request bounded by semaphore."""
    payload = build_realistic_payload(index, run_tag=run_tag)
    async with sem:
        t0 = time.perf_counter()
        try:
            resp = await client.post("/v1/evaluate", json=payload)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
        except httpx.HTTPError:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return _Sample(status_code=0, client_ms=elapsed_ms, server_ms=None, degraded=False)

    server_ms: float | None = None
    degraded = False
    if resp.status_code == 200:
        try:
            body = resp.json()
            raw_lat = body.get("latency_ms")
            if isinstance(raw_lat, (int, float)):
                server_ms = float(raw_lat)
            degraded = bool(body.get("degraded", False))
        except Exception:
            pass
    return _Sample(
        status_code=resp.status_code,
        client_ms=elapsed_ms,
        server_ms=server_ms,
        degraded=degraded,
    )


async def _run_tier(
    client: httpx.AsyncClient,
    *,
    label: str,
    concurrency: int,
    total_requests: int,
    run_tag: str,
    offset: int,
) -> ConcurrencyLevelResult:
    """Run one concurrent batch and summarize client + server percentiles."""
    sem = asyncio.Semaphore(max(1, concurrency))
    wall_t0 = time.perf_counter()
    tasks = [
        _send_one(client, sem, offset + idx, f"{run_tag}_{label}")
        for idx in range(max(1, total_requests))
    ]
    samples = await asyncio.gather(*tasks)
    duration_sec = max(1e-6, time.perf_counter() - wall_t0)

    status_counter = Counter(s.status_code for s in samples)
    error_count = sum(1 for s in samples if s.status_code != 200)
    degraded_count = sum(1 for s in samples if s.degraded)
    client_times = sorted(s.client_ms for s in samples)
    server_times = sorted(s.server_ms for s in samples if s.server_ms is not None)

    return ConcurrencyLevelResult(
        label=label,
        concurrency=concurrency,
        total_requests=len(samples),
        duration_sec=round(duration_sec, 4),
        rps=round(len(samples) / duration_sec, 2),
        status_counts=dict(sorted(status_counter.items())),
        error_count=error_count,
        error_rate_pct=round((error_count / len(samples)) * 100.0, 3),
        degraded_count=degraded_count,
        p50_ms=round(_percentile(client_times, 50.0), 3),
        p95_ms=round(_percentile(client_times, 95.0), 3),
        p99_ms=round(_percentile(client_times, 99.0), 3),
        mean_ms=round(sum(client_times) / len(client_times), 3),
        max_ms=round(client_times[-1], 3),
        server_p50_ms=round(_percentile(server_times, 50.0), 3),
        server_p95_ms=round(_percentile(server_times, 95.0), 3),
        server_p99_ms=round(_percentile(server_times, 99.0), 3),
    )


async def run_load_benchmark(
    base_url: str = "http://localhost:8000",
    *,
    warmup_requests: int = 50,
    concurrency_levels: Sequence[int] = (10, 25, 50),
    requests_per_level: int = 300,
    chaos_requests: int = 100,
    chaos_concurrency: int = 25,
    chaos_redis_docker: bool = False,
    chaos_transport: httpx.AsyncBaseTransport | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_sec: float = 15.0,
) -> BenchmarkReport:
    """Execute warm-up, concurrency tiers, and optional Redis-down chaos pass."""
    run_tag = uuid.uuid4().hex[:8]
    max_conn = max([10, *concurrency_levels, chaos_concurrency]) + 16
    limits = httpx.Limits(max_connections=max_conn, max_keepalive_connections=max_conn)

    client_kwargs: dict[str, object] = {
        "base_url": base_url,
        "limits": limits,
        "timeout": timeout_sec,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    tiers: list[ConcurrencyLevelResult] = []
    idx_offset = 0

    async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
        if warmup_requests > 0:
            await _run_tier(
                client,
                label="warmup",
                concurrency=min(15, max_conn),
                total_requests=warmup_requests,
                run_tag=run_tag,
                offset=idx_offset,
            )
            idx_offset += warmup_requests

        for conc in concurrency_levels:
            res = await _run_tier(
                client,
                label=f"c={conc}",
                concurrency=conc,
                total_requests=requests_per_level,
                run_tag=run_tag,
                offset=idx_offset,
            )
            tiers.append(res)
            idx_offset += requests_per_level

    chaos_res: ConcurrencyLevelResult | None = None
    if chaos_transport is not None:
        chaos_kwargs: dict[str, object] = {
            "base_url": base_url,
            "limits": limits,
            "timeout": timeout_sec,
            "transport": chaos_transport,
        }
        async with httpx.AsyncClient(**chaos_kwargs) as chaos_client:  # type: ignore[arg-type]
            chaos_res = await _run_tier(
                chaos_client,
                label="chaos_redis_down",
                concurrency=chaos_concurrency,
                total_requests=chaos_requests,
                run_tag=run_tag,
                offset=idx_offset,
            )
    elif chaos_redis_docker:
        subprocess.run(["docker", "compose", "stop", "redis"], check=True)
        try:
            async with httpx.AsyncClient(**client_kwargs) as chaos_client:  # type: ignore[arg-type]
                chaos_res = await _run_tier(
                    chaos_client,
                    label="chaos_redis_down",
                    concurrency=chaos_concurrency,
                    total_requests=chaos_requests,
                    run_tag=run_tag,
                    offset=idx_offset,
                )
        finally:
            subprocess.run(["docker", "compose", "start", "redis"], check=True)
            await asyncio.sleep(1.5)

    cpu_cnt = os.cpu_count() or 1
    env_note = f"{platform.system()} {platform.release()} ({platform.machine()}, {cpu_cnt} CPUs)"

    return BenchmarkReport(
        base_url=base_url,
        warmup_requests=warmup_requests,
        traffic_mix="50% UPI / 30% Card / 20% COD (unique SHA-256 hashes per request)",
        environment_note=env_note,
        tiers=tuple(tiers),
        chaos_tier=chaos_res,
    )


def render_benchmark_markdown(report: BenchmarkReport) -> str:
    """Render concise Markdown summary table plus honest hardware & load-tool caveats."""
    lines = [
        "# PaymentProject Phase 5 Load & Chaos Benchmark Report",
        "",
        f"- **Target Endpoint:** `{report.base_url}/v1/evaluate`",
        f"- **Warm-Up Phase (Discarded):** `{report.warmup_requests}` requests",
        f"- **Workload Profile:** `{report.traffic_mix}`",
        f"- **Host Environment:** `{report.environment_note}`",
        "- **SLOs:** `<35ms` p99 target (`<100ms` hard timeout budget)",
        "",
        "## 1. Concurrency Scaling Results (`POST /v1/evaluate`)",
        "",
        (
            "| Tier | Total Req | RPS | Error % | Status Counts | "
            "Client p50 (ms) | Client p95 (ms) | Client p99 (ms) | Server p99 (ms) |"
        ),
        "| :--- | ---: | ---: | ---: | :--- | ---: | ---: | ---: | ---: |",
    ]
    all_rows = list(report.tiers)
    if report.chaos_tier is not None:
        all_rows.append(report.chaos_tier)

    for r in all_rows:
        counts_str = ", ".join(f"{k}:{v}" for k, v in r.status_counts.items())
        if r.degraded_count > 0:
            counts_str = f"{counts_str} (degraded:{r.degraded_count})"
        lines.append(
            f"| `{r.label}` | {r.total_requests} | {r.rps:.1f} | {r.error_rate_pct:.2f}% | "
            f"`{counts_str}` | {r.p50_ms:.2f} | {r.p95_ms:.2f} | {r.p99_ms:.2f} | "
            f"{r.server_p99_ms:.2f} |"
        )

    lines.extend(
        [
            "",
            "## 2. Engineering Notes & Hardware Caveats",
            (
                "- **Unique Entity Hashing:** Every request generates fresh `order_hash`, "
                "`account_hash`, and `device_hash` SHA-256 digests so Layer-1 Redis velocity caps "
                "do not short-circuit ONNX inference or Smart Routing (`c=10/25/50` exercises the "
                "full Q1/Q2/Q3 hot path)."
            ),
            (
                "- **Single-Host Contention Caveat:** Local Docker Desktop benchmarks share CPU "
                "cores and WSL2 loopback networking across PostgreSQL, Redis, ClickHouse, FastAPI, "
                "outbox-worker, and the Python load generator itself. Dedicated bare-metal "
                "hosts isolate client load generation from API workers."
            ),
            (
                "- **Redis Chaos Behavior:** During `chaos_redis_down`, `RedisFeatureStore` trips "
                "its `<15ms` socket timeout and falls back cleanly to in-memory NPCI Beta priors "
                "(`200 OK`, `degraded=True`, `redis_sr_fallback`)."
            ),
            (
                "- **When to Graduate to `k6` / Distributed `Locust`:** Upgrade to Go-based "
                "`k6` or multi-worker `Locust` once single-node Python event-loop / JSON "
                "overhead approaches `>1,500-2,000 RPS` or when running sustained multi-hour "
                "soak tests across multi-AZ Kubernetes pods."
            ),
            "",
        ]
    )
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark PaymentProject /v1/evaluate.")
    parser.add_argument("--base-url", type=str, default="http://localhost:8000")
    parser.add_argument("--warmup", type=int, default=50)
    parser.add_argument("--concurrency", type=str, default="10,25,50")
    parser.add_argument("--requests-per-level", type=int, default=300)
    parser.add_argument("--chaos-requests", type=int, default=100)
    parser.add_argument("--chaos-concurrency", type=int, default=25)
    parser.add_argument("--chaos-docker-redis", action="store_true")
    parser.add_argument("--report-output", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for Phase 5 load & Redis chaos benchmarks."""
    args = _parse_args(argv)
    levels = tuple(int(c.strip()) for c in args.concurrency.split(",") if c.strip())
    report = asyncio.run(
        run_load_benchmark(
            base_url=args.base_url,
            warmup_requests=args.warmup,
            concurrency_levels=levels,
            requests_per_level=args.requests_per_level,
            chaos_requests=args.chaos_requests,
            chaos_concurrency=args.chaos_concurrency,
            chaos_redis_docker=args.chaos_docker_redis,
        )
    )
    if args.report_output is not None:
        args.report_output.parent.mkdir(parents=True, exist_ok=True)
        args.report_output.write_text(render_benchmark_markdown(report), encoding="utf-8")
    print(json.dumps(report.model_dump(), indent=2))


if __name__ == "__main__":
    main()
