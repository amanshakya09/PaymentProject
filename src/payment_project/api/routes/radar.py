"""API Route (CQRS Read + SRP): ClickHouse-backed Live Bank Outage Radar and health probes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from payment_project.api.schemas import (
    HealthResponse,
    RadarBankItem,
    RadarSummaryResponse,
    ReadyResponse,
)
from payment_project.dependencies import AppContainer, get_container, get_telemetry_reader
from payment_project.domain.ports import TelemetryReadPort

router = APIRouter(tags=["radar-and-health"])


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
