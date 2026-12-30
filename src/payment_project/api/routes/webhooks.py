"""API Route (SRP): Raw-byte HMAC-verified POST /v1/webhooks/{provider} endpoint."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool

from payment_project.api.schemas import RescueRecommendationResponse, WebhookResponse
from payment_project.application import IngestWebhookUseCase
from payment_project.dependencies import get_webhook_use_cases

router = APIRouter(prefix="/v1", tags=["webhooks"])


@router.post("/webhooks/{provider}", response_model=WebhookResponse)
async def ingest_provider_webhook(
    provider: Literal["razorpay", "cashfree"],
    request: Request,
    use_cases: Annotated[dict[str, IngestWebhookUseCase], Depends(get_webhook_use_cases)],
) -> WebhookResponse:
    """Verify raw signature bytes and ingest provider payment or bank downtime events."""
    use_case = use_cases.get(provider)
    if use_case is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Webhook handler for '{provider}' requires active OLTP persistence.",
        )

    raw_body = await request.body()
    try:
        res = await run_in_threadpool(use_case.ingest, request.headers, raw_body)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if res.status == "invalid_signature":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook signature.",
        )

    rescue_resp = (
        RescueRecommendationResponse(
            strategy=res.rescue.strategy,
            switch_pg=res.rescue.switch_pg,
            verify_first=res.rescue.verify_first,
            require_fresh_2fa=res.rescue.require_fresh_2fa,
            user_message=res.rescue.user_message,
        )
        if res.rescue is not None
        else None
    )
    return WebhookResponse(
        status=res.status,
        provider_event_id=res.provider_event_id,
        applied_state=res.applied_state,
        downtime_events_applied=res.downtime_events_applied,
        rescue=rescue_resp,
    )
