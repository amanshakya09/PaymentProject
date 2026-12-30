"""ML Inference Adapters (SRP): Exports CPU ONNX Runtime scorers implementing domain ports."""

from payment_project.adapters.ml.onnx_inference import AtoOnnxScorer

__all__ = ["AtoOnnxScorer"]
