"""API Route (SRP): Synchronous POST /v1/evaluate hot path (<100ms budget, <35ms p99)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends

from payment_project.api.schemas import EvaluateRequest, EvaluateResponse
from payment_project.application import EvaluatePaymentUseCase
from payment_project.dependencies import get_evaluate_use_case

router = APIRouter(prefix="/v1", tags=["evaluate"])


@router.post("/evaluate", response_model=EvaluateResponse)
def evaluate_payment(
    payload: EvaluateRequest,
    background_tasks: BackgroundTasks,
    use_case: Annotated[EvaluatePaymentUseCase, Depends(get_evaluate_use_case)],
) -> EvaluateResponse:
    """Run synchronous non-custodial Q1/Q2/Q3 checkout evaluation without OLAP/LLM calls."""
    command = payload.to_command()
    result = use_case.evaluate(command, defer_persistence=True)
    background_tasks.add_task(use_case.persist_evaluation, command, result)
    return EvaluateResponse.from_domain(result)
