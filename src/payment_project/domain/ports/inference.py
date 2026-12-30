"""Port Contract (DIP + ISP): Runtime scoring Protocols decoupling ONNX/ML adapters."""

from __future__ import annotations

from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from payment_project.domain.models import (
    AtoModelMetadata,
    AtoVelocitySignals,
    CodCheckoutSignals,
    CodModelMetadata,
)


class BinaryRiskScorerPort(Protocol):
    """Generic batch binary risk scorer Protocol for CPU inference adapters."""

    def predict_batch(self, features: NDArray[np.float32]) -> NDArray[np.float64]: ...


class AtoScorerPort(BinaryRiskScorerPort, Protocol):
    """Protocol for Pillar 2 UPI ATO scoring with metadata and single-request inference."""

    @property
    def metadata(self) -> AtoModelMetadata: ...

    def predict_one(self, signals: AtoVelocitySignals) -> float: ...


class CodScorerPort(BinaryRiskScorerPort, Protocol):
    """Protocol for Pillar 3 COD/RTO scoring with metadata and single-request inference."""

    @property
    def metadata(self) -> CodModelMetadata: ...

    def predict_one(self, signals: CodCheckoutSignals) -> float: ...
