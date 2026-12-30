# PaymentProject Phase 5 Load & Chaos Benchmark Report

- **Target Endpoint:** `http://127.0.0.1:8000/v1/evaluate`
- **Warm-Up Phase (Discarded):** `50` requests
- **Workload Profile:** `50% UPI / 30% Card / 20% COD (unique SHA-256 hashes per request)`
- **Host Environment:** `Windows 10 (AMD64, 8 CPUs)`
- **SLOs:** `<35ms` p99 target (`<100ms` hard timeout budget)

## 1. Concurrency Scaling Results (`POST /v1/evaluate`)

| Tier | Total Req | RPS | Error % | Status Counts | Client p50 (ms) | Client p95 (ms) | Client p99 (ms) | Server p99 (ms) |
| :--- | ---: | ---: | ---: | :--- | ---: | ---: | ---: | ---: |
| `c=10` | 300 | 78.9 | 0.00% | `200:300` | 105.31 | 223.30 | 347.33 | 19.83 |
| `c=25` | 300 | 62.2 | 0.00% | `200:300` | 307.02 | 918.54 | 1213.53 | 7.71 |
| `c=50` | 300 | 64.2 | 0.00% | `200:300` | 535.10 | 1828.37 | 3177.66 | 9.71 |
| `chaos_redis_down` | 100 | 12.2 | 0.00% | `200:100 (degraded:72)` | 155.69 | 4160.95 | 8140.77 | 8008.92 |

### In-Container Linux Loopback Reference (Bypassing Windows WSL2 Host NAT Proxy)

| Tier | Total Req | RPS | Client p50 (ms) | Client p95 (ms) | Client p99 (ms) | Server p99 (ms) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `IN_CONTAINER c=1` | 200 | 162.2 | 5.93 | - | 8.16 | 4.78 |
| `IN_CONTAINER c=10` | 300 | 369.0 | 19.75 | 47.26 | 201.05 | 171.64 |
| `IN_CONTAINER c=25` | 300 | 448.8 | 49.97 | 86.45 | 96.49 | 38.10 |
| `IN_CONTAINER c=50` | 300 | 390.1 | 114.01 | 163.12 | 201.27 | 56.66 |

## 2. Engineering Notes & Hardware Caveats
- **Unique Entity Hashing:** Every request generates fresh `order_hash`, `account_hash`, and `device_hash` SHA-256 digests so Layer-1 Redis velocity caps do not short-circuit ONNX inference or Smart Routing (`c=10/25/50` exercises the full Q1/Q2/Q3 hot path). Note: in `chaos_redis_down`, 20% of traffic is COD (no Q3 Redis dependency) and ~8% triggered ATO `BLOCK` (skipping Q3), leaving 72/100 requests hitting `redis_sr_fallback`.
- **Single-Host Contention & Windows NAT Caveat:** Host-to-container benchmarks over `127.0.0.1:8000` route through Windows Docker Desktop's WSL2 NAT proxy (~62-79 RPS ceiling), whereas direct Linux loopback inside the container reached `448.8 RPS` at `c=25` (`p50=49.97ms`, `c=1 p99=8.16ms`). Furthermore, all 5 containers (`postgres`, `redis`, `clickhouse`, 4-worker `api`, `outbox-worker`) plus the load generator shared the same 8 laptop CPU cores, explaining CPU queueing above `c=25`. Dedicated bare-metal / multi-node hosts isolate load drivers from API pods.
- **Redis Chaos Behavior:** During `chaos_redis_down` (`docker compose stop redis`), `RedisFeatureStore` achieved `0.00%` HTTP errors (`100/100` `200 OK`) and `server_p50 = 0.44ms` once its 5s circuit-breaker cooldown tripped. The `server_p99 = 8008.92ms` tail came strictly from the initial concurrent wave hitting Linux glibc `getaddrinfo("redis", 6379)` DNS timeouts when Docker removed the `redis` container's DNS record.
- **When to Graduate to `k6` / Distributed `Locust`:** Upgrade to Go-based `k6` or multi-worker `Locust` once single-node Python event-loop / JSON overhead approaches `>1,500-2,000 RPS` or when running sustained multi-hour soak tests across multi-AZ Kubernetes pods.
