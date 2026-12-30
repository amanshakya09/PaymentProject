"""Adapter Pattern + SRP: CPU ONNX Runtime scorers implementing AtoScorerPort and CodScorerPort."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
from numpy.typing import NDArray

from payment_project.domain.cod.cod_policy import (
    COD_MODEL_FEATURES,
    cod_signals_to_feature_vector,
)
from payment_project.domain.fraud.ato_policy import (
    ATO_MODEL_FEATURES,
    signals_to_feature_vector,
)
from payment_project.domain.models import (
    AtoModelMetadata,
    AtoVelocitySignals,
    CodCheckoutSignals,
    CodModelMetadata,
)


class _LightGbmOnnxBase:
    """Shared CPU ONNX Runtime wrapper enforcing schema contracts and shape checks."""

    def __init__(
        self,
        onnx_path: Path,
        *,
        actual_features: tuple[str, ...],
        expected_features: tuple[str, ...],
        contract_name: str,
    ) -> None:
        if actual_features != expected_features:
            raise ValueError(
                f"ONNX metadata feature_names mismatch against {contract_name} contract."
            )
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(onnx_path),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        self._input_name = str(self._session.get_inputs()[0].name)
        outputs = self._session.get_outputs()
        self._prob_output_name = str(outputs[1].name if len(outputs) > 1 else outputs[0].name)
        self._num_features = len(expected_features)

    def predict_batch(self, features: NDArray[np.float32]) -> NDArray[np.float64]:
        """Score a (N, F) float32 batch and return positive-class probabilities."""
        arr = np.asarray(features, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[1] != self._num_features:
            raise ValueError(f"Expected shape (N, {self._num_features}), got {tuple(arr.shape)}.")
        raw_out = self._session.run([self._prob_output_name], {self._input_name: arr})[0]
        probs = np.asarray(raw_out, dtype=np.float64)
        if probs.ndim == 2 and probs.shape[1] >= 2:
            return probs[:, 1]
        return probs.reshape(-1)


class AtoOnnxScorer(_LightGbmOnnxBase):
    """Low-latency CPU ONNX Runtime scorer for PaySim-trained ATO LightGBM models."""

    def __init__(self, onnx_path: Path, metadata: AtoModelMetadata) -> None:
        super().__init__(
            onnx_path,
            actual_features=metadata.feature_names,
            expected_features=ATO_MODEL_FEATURES,
            contract_name="ATO_MODEL_FEATURES",
        )
        self._metadata = metadata

    @classmethod
    def from_model_dir(
        cls,
        onnx_path: Path,
        metadata_path: Path | None = None,
    ) -> AtoOnnxScorer:
        """Load ATO ONNX session and its companion JSON metadata sidecar."""
        meta_file = metadata_path or onnx_path.with_suffix(".meta.json")
        raw = json.loads(meta_file.read_text(encoding="utf-8"))
        return cls(onnx_path, AtoModelMetadata.model_validate(raw))

    @property
    def metadata(self) -> AtoModelMetadata:
        """Return validated ATO ONNX model metadata."""
        return self._metadata

    def predict_one(self, signals: AtoVelocitySignals) -> float:
        """Score one ATO request tensor in <1ms."""
        return float(self.predict_batch(signals_to_feature_vector(signals))[0])


class CodOnnxScorer(_LightGbmOnnxBase):
    """Low-latency CPU ONNX Runtime scorer for COD/RTO LightGBM gatekeeper models."""

    def __init__(self, onnx_path: Path, metadata: CodModelMetadata) -> None:
        super().__init__(
            onnx_path,
            actual_features=metadata.feature_names,
            expected_features=COD_MODEL_FEATURES,
            contract_name="COD_MODEL_FEATURES",
        )
        self._metadata = metadata

    @classmethod
    def from_model_dir(
        cls,
        onnx_path: Path,
        metadata_path: Path | None = None,
    ) -> CodOnnxScorer:
        """Load COD ONNX session and its companion JSON metadata sidecar."""
        meta_file = metadata_path or onnx_path.with_suffix(".meta.json")
        raw = json.loads(meta_file.read_text(encoding="utf-8"))
        return cls(onnx_path, CodModelMetadata.model_validate(raw))

    @property
    def metadata(self) -> CodModelMetadata:
        """Return validated COD ONNX model metadata."""
        return self._metadata

    def predict_one(self, signals: CodCheckoutSignals) -> float:
        """Score one COD checkout tensor in <1ms."""
        return float(self.predict_batch(cod_signals_to_feature_vector(signals))[0])
