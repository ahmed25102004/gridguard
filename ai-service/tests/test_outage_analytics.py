"""
FastAPI Integration & Analytics Endpoint Tests (Sprint 3 - Task 4/5)
GridGuard AI - AI Service (Tabular ML & Grid Diagnostics)
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
"""

import sys
import os
import time
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

# Ensure ai-service root is in sys.path
ai_service_dir = Path(__file__).resolve().parent.parent
if str(ai_service_dir) not in sys.path:
    sys.path.insert(0, str(ai_service_dir))

from src.main import app
from src.routes.analytics import AnalyticsEngineManager
from src.schemas.analytics import (
    OutageStatisticsResponse,
    DescriptiveStatsSchema,
    RelativeRiskResponse,
    FailureRateResponse,
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    """
    Creates a pre-warmed TestClient instance.
    Simulates application lifespan startup and precomputes analytical matrices.
    """
    AnalyticsEngineManager.warm_up()
    with TestClient(app) as test_client:
        yield test_client


# -----------------------------------------------------------------------------
# 1. Primary Aggregate Endpoint Tests (GET /analytics/outage-statistics)
# -----------------------------------------------------------------------------

def test_get_outage_statistics_success_and_schema(client: TestClient):
    """
    Verify GET /analytics/outage-statistics returns 200, valid Pydantic schema,
    correct MTTR, and 95th percentile outage duration as required by the brief.
    """
    response = client.get("/analytics/outage-statistics")
    assert response.status_code == 200

    data = response.json()

    # Validate against OutageStatisticsResponse schema
    validated = OutageStatisticsResponse.model_validate(data)

    assert validated.service == "GridGuard Tabular ML Analytics Service"
    assert validated.total_records == 50000

    # Brief explicit requirement: MTTR and 95th percentile outage duration
    assert pytest.approx(validated.mttr_minutes, abs=1e-2) == 152.09
    assert pytest.approx(validated.p95_outage_duration_minutes, abs=1e-2) == 286.0

    # Verify overall MTTR descriptive stats
    assert validated.overall_mttr.n == 50000
    assert pytest.approx(validated.overall_mttr.median, abs=1e-2) == 152.0
    assert pytest.approx(validated.overall_mttr.std, abs=1e-2) == 85.81

    # Verify grouped distributions exist
    assert "Transformer" in validated.mttr_by_asset_type
    assert "ABB" in validated.mttr_by_manufacturer
    assert "5–15 years" in validated.mttr_by_age_category
    assert "Equipment Failure" in validated.mttr_by_outage_cause

    # Verify weather impact & inferential tests
    assert "Sunny" in validated.weather_condition_metrics
    assert validated.weather_anova.is_significant is False
    assert "Storm" in validated.weather_pairwise_mann_whitney

    # Verify latency satisfies < 50ms SLA
    assert validated.query_latency_ms < 50.0


def test_get_outage_statistics_with_asset_type_filter(client: TestClient):
    """Verify filtering by asset_type returns specific MTTR/P95 for that asset class."""
    response = client.get("/analytics/outage-statistics?asset_type=Transformer")
    assert response.status_code == 200
    data = response.json()

    assert data["total_records"] == 50000
    # Active MTTR and P95 should match Transformer stats
    tf_stats = data["mttr_by_asset_type"]["Transformer"]
    assert pytest.approx(data["mttr_minutes"], rel=1e-4) == tf_stats["mean"]
    assert pytest.approx(data["p95_outage_duration_minutes"], rel=1e-4) == tf_stats["p95"]

    # 404 for unknown asset type
    res_404 = client.get("/analytics/outage-statistics?asset_type=NonExistentDevice")
    assert res_404.status_code == 404
    assert "Asset type 'NonExistentDevice' not found" in res_404.json()["detail"]


def test_get_outage_statistics_with_manufacturer_filter(client: TestClient):
    """Verify filtering by manufacturer returns specific MTTR/P95 for that OEM."""
    response = client.get("/analytics/outage-statistics?manufacturer=Siemens")
    assert response.status_code == 200
    data = response.json()

    siemens_stats = data["mttr_by_manufacturer"]["Siemens"]
    assert pytest.approx(data["mttr_minutes"], rel=1e-4) == siemens_stats["mean"]

    # 404 for unknown manufacturer
    res_404 = client.get("/analytics/outage-statistics?manufacturer=UnknownOEM")
    assert res_404.status_code == 404


def test_get_outage_statistics_with_weather_filter(client: TestClient):
    """Verify filtering by weather_condition returns specific metrics for that condition."""
    response = client.get("/analytics/outage-statistics?weather_condition=Storm")
    assert response.status_code == 200
    data = response.json()

    storm_stats = data["weather_condition_metrics"]["Storm"]
    assert pytest.approx(data["mttr_minutes"], rel=1e-4) == storm_stats["mean_duration"]
    assert pytest.approx(data["p95_outage_duration_minutes"], rel=1e-4) == storm_stats["p95_duration"]

    # 404 for unknown weather
    res_404 = client.get("/analytics/outage-statistics?weather_condition=Blizzard")
    assert res_404.status_code == 404


# -----------------------------------------------------------------------------
# 2. Granular MTTR Endpoint Tests (GET /analytics/mttr)
# -----------------------------------------------------------------------------

def test_get_mttr_overall(client: TestClient):
    """Verify GET /analytics/mttr without parameters returns overall MTTR."""
    response = client.get("/analytics/mttr")
    assert response.status_code == 200
    data = response.json()

    validated = DescriptiveStatsSchema.model_validate(data)
    assert validated.n == 50000
    assert pytest.approx(validated.mean, abs=1e-2) == 152.09
    assert pytest.approx(validated.p95, abs=1e-2) == 286.0


@pytest.mark.parametrize("group_dim", ["asset_type", "manufacturer", "age_category", "outage_cause"])
def test_get_mttr_grouped_by_valid_dimensions(client: TestClient, group_dim: str):
    """Verify GET /analytics/mttr?group_by={dim} returns grouped dictionary."""
    response = client.get(f"/analytics/mttr?group_by={group_dim}")
    assert response.status_code == 200
    data = response.json()

    assert isinstance(data, dict)
    assert len(data) >= 3

    for grp_name, st in data.items():
        v = DescriptiveStatsSchema.model_validate(st)
        assert v.n > 0
        assert v.mean > 0.0


def test_get_mttr_invalid_group_by(client: TestClient):
    """Verify 400 Bad Request for unsupported grouping dimension."""
    response = client.get("/analytics/mttr?group_by=invalid_dim")
    assert response.status_code == 400
    assert "Invalid group_by" in response.json()["detail"]


# -----------------------------------------------------------------------------
# 3. Granular Failure Distribution Tests (GET /analytics/failure-distributions)
# -----------------------------------------------------------------------------

def test_get_failure_distributions_summary(client: TestClient):
    """Verify GET /analytics/failure-distributions returns full dataset summary."""
    response = client.get("/analytics/failure-distributions")
    assert response.status_code == 200
    data = response.json()

    assert data["total_records"] == 50000
    assert "by_asset_type" in data
    assert "by_manufacturer" in data
    assert "by_severity" in data
    assert "by_outage_cause" in data
    assert data["has_valid_exposure_denominator"] is False


def test_get_failure_distributions_single_dimension(client: TestClient):
    """Verify GET /analytics/failure-distributions?dimension=asset_type."""
    response = client.get("/analytics/failure-distributions?dimension=asset_type")
    assert response.status_code == 200
    data = response.json()

    assert data["dimension"] == "asset_type"
    dist = data["distribution"]
    assert set(dist.keys()) == {"Cable", "Switch", "Transformer", "Pole", "Meter"}
    assert dist["Cable"]["count"] == 10169


def test_get_failure_distributions_cross_tab(client: TestClient):
    """Verify GET /analytics/failure-distributions?cross_tab=asset_type,severity."""
    response = client.get("/analytics/failure-distributions?cross_tab=asset_type,severity")
    assert response.status_code == 200
    data = response.json()

    assert data["cross_tabulation"] == ["asset_type", "severity"]
    assert "table" in data
    assert "Cable" in data["table"]
    assert "High" in data["table"]["Cable"]


def test_get_failure_distributions_invalid_cross_tab(client: TestClient):
    """Verify 400 Bad Request when cross_tab format is invalid."""
    response = client.get("/analytics/failure-distributions?cross_tab=only_one_dim")
    assert response.status_code == 400


# -----------------------------------------------------------------------------
# 4. Granular Weather Impact Tests (GET /analytics/weather-impact)
# -----------------------------------------------------------------------------

def test_get_weather_impact_endpoint(client: TestClient):
    """Verify GET /analytics/weather-impact returns ANOVA and pairwise Mann-Whitney U."""
    response = client.get("/analytics/weather-impact")
    assert response.status_code == 200
    data = response.json()

    assert data["total_records"] == 50000
    assert data["baseline_condition"] == "Sunny"
    assert "condition_metrics" in data
    assert "anova_result" in data
    assert "pairwise_mann_whitney" in data

    anova = data["anova_result"]
    assert pytest.approx(anova["f_statistic"], abs=1e-2) == 1.16
    assert pytest.approx(anova["p_value"], abs=1e-2) == 0.33
    assert anova["is_significant"] is False

    mw = data["pairwise_mann_whitney"]
    assert "Storm" in mw
    assert mw["Storm"]["baseline_condition"] == "Sunny"
    assert mw["Storm"]["correction_method"] == "Bonferroni (m=4)"


# -----------------------------------------------------------------------------
# 5. Relative Risk & Failure Rate Calculation Endpoints (POST)
# -----------------------------------------------------------------------------

def test_post_relative_risk_endpoint(client: TestClient):
    """
    Verify POST /analytics/relative-risk/{condition} calculates RR
    when valid operational exposure hours are supplied.
    """
    payload = {
        "condition_exposure": 500.0,    # 500 hours of storms
        "baseline_exposure": 5000.0,    # 5,000 hours of sunny
        "exposure_unit": "operating_hours",
    }
    response = client.post("/analytics/relative-risk/Storm", json=payload)
    assert response.status_code == 200
    data = response.json()

    validated = RelativeRiskResponse.model_validate(data)
    assert validated.condition == "Storm"
    assert validated.baseline_condition == "Sunny"
    assert validated.condition_failures == 10065
    assert validated.baseline_failures == 10025
    assert validated.condition_exposure == 500.0
    assert validated.baseline_exposure == 5000.0
    # Expected RR = (10065/500) / (10025/5000) = 20.13 / 2.005 = 10.04x
    assert pytest.approx(validated.relative_risk, abs=1e-2) == 10.04


def test_post_relative_risk_invalid_exposure(client: TestClient):
    """Verify 422 Unprocessable Entity for negative or zero exposure."""
    payload = {
        "condition_exposure": -100.0,
        "baseline_exposure": 5000.0,
    }
    response = client.post("/analytics/relative-risk/Storm", json=payload)
    assert response.status_code == 422


def test_post_failure_rate_endpoint(client: TestClient):
    """
    Verify POST /analytics/failure-rate/{asset_type} calculates lambda
    when valid installed population is supplied.
    """
    payload = {
        "denominator": 50000.0,  # 50,000 installed transformers
        "denominator_unit": "installed_transformers",
    }
    response = client.post("/analytics/failure-rate/Transformer", json=payload)
    assert response.status_code == 200
    data = response.json()

    validated = FailureRateResponse.model_validate(data)
    assert validated.failure_count == 10020
    assert validated.denominator == 50000.0
    # Lambda = 10,020 / 50,000 = 0.2004 failures/transformer
    assert pytest.approx(validated.failure_rate, rel=1e-4) == 0.2004


# -----------------------------------------------------------------------------
# 6. Performance & Latency SLA (< 50ms)
# -----------------------------------------------------------------------------

def test_api_latency_sla_under_50ms(client: TestClient):
    """
    Verify 20 consecutive requests all execute well under the 50ms SLA.
    """
    latencies = []
    for _ in range(20):
        t0 = time.perf_counter()
        res = client.get("/analytics/outage-statistics")
        t_elapsed_ms = (time.perf_counter() - t0) * 1000
        assert res.status_code == 200
        latencies.append(t_elapsed_ms)

    avg_latency = sum(latencies) / len(latencies)
    p95_latency = sorted(latencies)[int(0.95 * len(latencies))]

    print(f"\nAPI Benchmark: Avg = {avg_latency:.2f}ms, P95 = {p95_latency:.2f}ms")
    assert avg_latency < 50.0
    assert p95_latency < 50.0
