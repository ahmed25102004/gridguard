"""
GridGuard AI - Routes Package
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
"""

from .analytics import router as analytics_router, AnalyticsEngineManager
from .predictive import router as predictive_router, PredictiveEngineManager
from .inference import router as inference_router, InferenceEngineManager

__all__ = [
    "analytics_router",
    "AnalyticsEngineManager",
    "predictive_router",
    "PredictiveEngineManager",
    "inference_router",
    "InferenceEngineManager",
]
