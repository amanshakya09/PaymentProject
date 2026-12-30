"""API Route (CQRS Read + SRP): ClickHouse-backed Live Bank Outage Radar and health probes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import HTMLResponse

from payment_project.api.schemas import (
    HealthResponse,
    RadarBankItem,
    RadarSummaryResponse,
    ReadyResponse,
)
from payment_project.dependencies import AppContainer, get_container, get_telemetry_reader
from payment_project.domain.ports import TelemetryReadPort

router = APIRouter(tags=["radar-and-health"])

_RADAR_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>PaymentProject — Live Bank Outage Radar</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #0b1120;
      --card: #111827;
      --border: #1f2937;
      --text: #e5e7eb;
      --muted: #9ca3af;
      --ok: #10b981;
      --warn: #f59e0b;
      --bad: #ef4444;
      --accent: #38bdf8;
    }
    body {
      margin: 0; padding: 24px;
      font-family: ui-sans-serif, system-ui, -apple-system, sans-serif;
      background: var(--bg); color: var(--text);
    }
    .wrap { max-width: 1120px; margin: 0 auto; }
    header {
      display: flex; flex-wrap: wrap; justify-content: space-between;
      align-items: center; gap: 12px; margin-bottom: 20px;
    }
    h1 { margin: 0; font-size: 1.4rem; }
    .sub { color: var(--muted); font-size: 0.9rem; margin-top: 4px; }
    .controls { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    select, button {
      background: var(--card); color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 8px 12px; font-size: 0.88rem; cursor: pointer;
    }
    .kpis {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 12px; margin-bottom: 20px;
    }
    .kpi {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 10px; padding: 14px 16px;
    }
    .kpi-label { color: var(--muted); font-size: 0.8rem; text-transform: uppercase; }
    .kpi-val { font-size: 1.5rem; font-weight: 700; margin-top: 6px; }
    .panel {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 10px; overflow-x: auto;
    }
    table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
    th, td { padding: 11px 14px; border-bottom: 1px solid var(--border); text-align: left; }
    th { color: var(--muted); font-weight: 600; font-size: 0.8rem; text-transform: uppercase; }
    td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
    .pill {
      display: inline-block; padding: 3px 9px; border-radius: 999px;
      font-size: 0.76rem; font-weight: 600;
    }
    .pill-ok { background: rgba(16, 185, 129, 0.16); color: var(--ok); }
    .pill-warn { background: rgba(245, 158, 11, 0.18); color: var(--warn); }
    .pill-bad { background: rgba(239, 68, 68, 0.18); color: var(--bad); }
    .status-bar { color: var(--muted); font-size: 0.84rem; margin-top: 12px; }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>Live Bank Outage Radar (BD vs TD Slicing)</h1>
        <div class="sub">
          ClickHouse async outbox telemetry &mdash; CUSUM trips only on Technical Declines (TD).
        </div>
      </div>
      <div class="controls">
        <span id="readyPill" class="pill pill-warn">Checking...</span>
        <select id="lookbackSelect" aria-label="Lookback window">
          <option value="15">Last 15 min</option>
          <option value="60" selected>Last 60 min</option>
          <option value="240">Last 240 min</option>
        </select>
        <button id="refreshBtn" type="button">Refresh Now</button>
      </div>
    </header>

    <section class="kpis">
      <div class="kpi">
        <div class="kpi-label">Active Corridors</div>
        <div class="kpi-val" id="kpiCorridors">0</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Success (OK)</div>
        <div class="kpi-val" id="kpiOk">0</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Business Declines (BD)</div>
        <div class="kpi-val" id="kpiBd">0</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Tech Declines (TD)</div>
        <div class="kpi-val" id="kpiTd">0</div>
      </div>
    </section>

    <section class="panel">
      <table>
        <thead>
          <tr>
            <th>Gateway</th>
            <th>Rail</th>
            <th>Issuer Bank</th>
            <th class="num">OK</th>
            <th class="num">BD (Customer)</th>
            <th class="num">TD (Bank/PG)</th>
            <th class="num">BD Rate</th>
            <th class="num">TD Rate</th>
            <th>Signal Diagnosis</th>
          </tr>
        </thead>
        <tbody id="radarBody"></tbody>
      </table>
    </section>
    <div class="status-bar" id="statusLine">Waiting for first poll...</div>
  </div>

  <script>
    const bodyEl = document.getElementById("radarBody");
    const lookbackEl = document.getElementById("lookbackSelect");
    const readyPillEl = document.getElementById("readyPill");
    const statusLineEl = document.getElementById("statusLine");

    function makeCell(text, isNumeric) {
      const td = document.createElement("td");
      td.textContent = text;
      if (isNumeric) {
        td.className = "num";
      }
      return td;
    }

    function classifyCorridor(row) {
      if (row.td_count >= 2 && row.td_rate >= 0.08) {
        return ["OUTAGE / HIGH TD", "pill pill-bad"];
      }
      if (row.bd_count >= 2 && row.bd_rate >= 0.15) {
        return ["BD SURGE (NO TRIP)", "pill pill-warn"];
      }
      return ["HEALTHY", "pill pill-ok"];
    }

    function renderEmpty(message) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 9;
      td.textContent = message;
      tr.appendChild(td);
      bodyEl.replaceChildren(tr);
    }

    async function refreshRadar() {
      const mins = lookbackEl.value || "60";
      try {
        const [readyRes, radarRes] = await Promise.all([
          fetch("/readyz"),
          fetch("/v1/radar/banks?lookback_minutes=" + encodeURIComponent(mins) + "&limit=50"),
        ]);

        if (readyRes.ok) {
          readyPillEl.textContent = "Stack Ready";
          readyPillEl.className = "pill pill-ok";
        } else {
          readyPillEl.textContent = "Degraded Mode";
          readyPillEl.className = "pill pill-warn";
        }

        if (!radarRes.ok) {
          renderEmpty("Radar API unavailable (" + radarRes.status + "). Check ClickHouse.");
          statusLineEl.textContent = "Poll error HTTP " + radarRes.status;
          return;
        }

        const data = await radarRes.json();
        const rows = Array.isArray(data.corridors) ? data.corridors : [];
        let sumOk = 0;
        let sumBd = 0;
        let sumTd = 0;

        if (rows.length === 0) {
          renderEmpty("No telemetry yet. Run: uv run python scripts/demo_outage_sim.py");
        } else {
          const frag = document.createDocumentFragment();
          for (const row of rows) {
            sumOk += Number(row.ok_count || 0);
            sumBd += Number(row.bd_count || 0);
            sumTd += Number(row.td_count || 0);

            const tr = document.createElement("tr");
            tr.appendChild(makeCell(String(row.gateway || "-"), false));
            tr.appendChild(makeCell(String(row.payment_rail || "-"), false));
            tr.appendChild(makeCell(String(row.issuer_bank_code || "-"), false));
            tr.appendChild(makeCell(String(row.ok_count ?? 0), true));
            tr.appendChild(makeCell(String(row.bd_count ?? 0), true));
            tr.appendChild(makeCell(String(row.td_count ?? 0), true));
            tr.appendChild(makeCell(((Number(row.bd_rate || 0)) * 100).toFixed(2) + "%", true));
            tr.appendChild(makeCell(((Number(row.td_rate || 0)) * 100).toFixed(2) + "%", true));

            const diagTd = document.createElement("td");
            const pill = document.createElement("span");
            const [label, cls] = classifyCorridor(row);
            pill.textContent = label;
            pill.className = cls;
            diagTd.appendChild(pill);
            tr.appendChild(diagTd);
            frag.appendChild(tr);
          }
          bodyEl.replaceChildren(frag);
        }

        document.getElementById("kpiCorridors").textContent = String(rows.length);
        document.getElementById("kpiOk").textContent = String(sumOk);
        document.getElementById("kpiBd").textContent = String(sumBd);
        document.getElementById("kpiTd").textContent = String(sumTd);
        statusLineEl.textContent = "Last updated at " + new Date().toLocaleTimeString();
      } catch (err) {
        renderEmpty("Failed to fetch telemetry: " + String(err));
        statusLineEl.textContent = "Network error polling /v1/radar/banks";
      }
    }

    document.getElementById("refreshBtn").addEventListener("click", refreshRadar);
    lookbackEl.addEventListener("change", refreshRadar);
    refreshRadar();
    setInterval(refreshRadar, 3000);
  </script>
</body>
</html>
"""


@router.get("/radar", response_class=HTMLResponse, include_in_schema=False)
def radar_ui() -> HTMLResponse:
    """Serve read-only ClickHouse Bank Outage Radar UI using safe DOM textContent."""
    return HTMLResponse(content=_RADAR_HTML)


@router.get("/healthz", response_model=HealthResponse)
def healthz() -> HealthResponse:
    """Process liveness endpoint."""
    return HealthResponse(status="ok")


@router.get("/readyz", response_model=ReadyResponse)
def readyz(
    response: Response,
    container: Annotated[AppContainer, Depends(get_container)],
) -> ReadyResponse:
    """Check runtime readiness across ONNX sessions, Redis, and PostgreSQL."""
    redis_ok = container.redis_ping()
    postgres_ok = container.postgres_ping()
    is_ready = redis_ok and postgres_ok and container.ato_onnx_loaded and container.cod_onnx_loaded
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(
        status="ready" if is_ready else "degraded",
        ato_onnx_loaded=container.ato_onnx_loaded,
        cod_onnx_loaded=container.cod_onnx_loaded,
        redis_ok=redis_ok,
        postgres_ok=postgres_ok,
    )


@router.get("/v1/radar/banks", response_model=RadarSummaryResponse)
def get_bank_outage_radar(
    reader: Annotated[TelemetryReadPort, Depends(get_telemetry_reader)],
    lookback_minutes: int = Query(default=60, ge=1, le=1440),
    limit: int = Query(default=50, ge=1, le=500),
) -> RadarSummaryResponse:
    """Serve asynchronous BD vs TD bank reliability slices from ClickHouse."""
    rows = reader.get_bank_radar_summary(lookback_minutes=lookback_minutes, limit=limit)
    return RadarSummaryResponse(
        lookback_minutes=lookback_minutes,
        corridors=[RadarBankItem.from_domain(r) for r in rows],
    )
