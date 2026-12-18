"""
GridGuard AI - Tabular ML ONNX Inference REST Routes
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Exposes low-latency ONNX Runtime failure-risk prediction endpoints:
  - POST /predict/failure-risk   (single 22-attribute asset, <10ms target)
  - POST /predict/batch-risk     (batch up to 5,000 assets, 1,000 assets <500ms)
  - GET  /predict/status         (ONNX session readiness, parity & memory metrics)
"""

from __future__ import annotations

import logging
from fastapi import APIRouter, HTTPException, status

from ..inference.tabular_predictor import (
    get_batch_inference_worker,
    get_tabular_predictor,
)
from ..schemas.prediction_payload import (
    BatchPredictionRequest,
    BatchPredictionResponse,
    InferenceStatusResponse,
    SinglePredictionRequest,
    SinglePredictionResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/predict", tags=["Tabular ONNX Inference"])
inference_router = router


class InferenceEngineManager:
    """Lifecycle manager that warms up ONNX Runtime sessions during FastAPI startup."""

    @classmethod
    def warm_up(cls) -> None:
        try:
            predictor = get_tabular_predictor()
            get_batch_inference_worker()
            status_info = predictor.get_status()
            logger.info(
                "ONNX Tabular Inference warmed up | models=%s | features=%d | mem=%.2fMB | parity=%s",
                status_info.loaded_models,
                status_info.num_features,
                status_info.session_memory_mb,
                status_info.parity_verified,
            )
        except Exception as exc:
            logger.warning("ONNX Tabular Inference warm-up deferred: %s", exc)


@router.post(
    "/failure-risk",
    response_model=SinglePredictionResponse,
    status_code=status.HTTP_200_OK,
    summary="Predict Failure Risk for a Single Grid Asset (ONNX Runtime)",
)
def predict_failure_risk(request: SinglePredictionRequest) -> SinglePredictionResponse:
    """
    Score a single 22-attribute electrical grid asset using the optimized ONNX
    Runtime inference session (LightGBM default, Gradient Boosting, or Ensemble).
    Missing/null sensor values are handled cleanly via pre-compiled imputer defaults.
    """
    try:
        predictor = get_tabular_predictor()
        return predictor.predict_one(request, model_name=request.model_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Single-asset ONNX inference failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"ONNX inference error: {exc}",
        ) from exc


@router.post(
    "/batch-risk",
    response_model=BatchPredictionResponse,
    status_code=status.HTTP_200_OK,
    summary="Batch Failure Risk Prediction for Grid Assets (ONNX Runtime)",
)
def predict_batch_risk(request: BatchPredictionRequest) -> BatchPredictionResponse:
    """
    Score a batch of 22-attribute grid assets in a single vectorized ONNX Runtime
    pass. Optimized to score 1,000 grid assets in under 500ms.
    """
    try:
        worker = get_batch_inference_worker()
        return worker.predict_batch(request.assets, model_name=request.model_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Batch ONNX inference failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Batch ONNX inference error: {exc}",
        ) from exc


@router.get(
    "/status",
    response_model=InferenceStatusResponse,
    status_code=status.HTTP_200_OK,
    summary="ONNX Runtime Inference Session Status & Parity Telemetry",
)
def inference_status() -> InferenceStatusResponse:
    """Return loaded ONNX models, thread config, memory footprint, and parity status."""
    predictor = get_tabular_predictor()
    return predictor.get_status()
