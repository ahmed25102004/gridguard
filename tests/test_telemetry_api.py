import json

import geoalchemy2.admin.dialects.sqlite as sqlite_admin
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.src.database import Base, get_db
from backend.src.helpers.auth import create_access_token, hash_password
from backend.src.main import app
from backend.src.models import Asset, Role, Substation, TelemetryAlert, TelemetryReading, User

SQLALCHEMY_TEST_DATABASE_URL = "sqlite:///:memory:"

test_engine = create_engine(
    SQLALCHEMY_TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(test_engine, "connect")
def setup_sqlite_spatial_functions(dbapi_connection, connection_record):
    dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
    dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
    dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)


TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(autouse=True)
def mock_redis(monkeypatch):
    import fakeredis
    from backend.src.helpers import login_protection, token_blacklist

    fake_redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(login_protection, "redis_client", fake_redis)
    monkeypatch.setattr(token_blacklist, "redis_client", fake_redis)
    return fake_redis


@pytest.fixture(scope="function")
def db_session():
    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()
    try:
        role_eng = Role(name="Engineer", description="Engineer")
        role_tech = Role(name="Technician", description="Technician")
        db.add_all([role_eng, role_tech])
        db.flush()

        eng1 = User(
            email="eng.scada1@gridguard.io",
            full_name="Cairo Engineer",
            hashed_password=hash_password("EngPass123!"),
            role_id=role_eng.id,
            substation_id=1,
            is_active=True,
        )
        tech1 = User(
            email="tech.scada1@gridguard.io",
            full_name="Field Tech",
            hashed_password=hash_password("TechPass123!"),
            role_id=role_tech.id,
            substation_id=1,
            is_active=True,
        )
        db.add_all([eng1, tech1])
        db.flush()

        sub1 = Substation(
            id=1,
            name="Cairo North Primary",
            code="SUB-CAI-01",
            location="30.0444, 31.2357",
            voltage_level_kv=220.0,
            status="OPERATIONAL",
            created_by_id=eng1.id,
        )
        sub2 = Substation(
            id=2,
            name="Alexandria West",
            code="SUB-ALX-02",
            location="31.2001, 29.9187",
            voltage_level_kv=132.0,
            status="OPERATIONAL",
            created_by_id=eng1.id,
        )
        db.add_all([sub1, sub2])
        db.flush()

        asset1 = Asset(
            asset_id="AST-TRF-001",
            name="Main Step-Down Transformer",
            asset_type="Transformer",
            manufacturer="ABB",
            substation_id=sub1.id,
            status="Active",
            health_score=95.0,
        )
        asset2 = Asset(
            asset_id="AST-SWT-002",
            name="Alexandria Switchgear",
            asset_type="Switch",
            manufacturer="Siemens",
            substation_id=sub2.id,
            status="Active",
            health_score=92.0,
        )
        db.add_all([asset1, asset2])
        db.commit()

        yield {"db": db, "eng1": eng1, "tech1": tech1, "asset1": asset1, "asset2": asset2}
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)


def _hdr(user: User) -> dict[str, str]:
    tok = create_access_token(
        data={
            "sub": user.email,
            "user_id": user.id,
            "role": user.role.name,
            "substation_id": user.substation_id,
        }
    )
    return {"Authorization": f"Bearer {tok}"}


def test_hardware_http_ingest_and_threshold_alerts(db_session):
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        eng1 = db_session["eng1"]
        tech1 = db_session["tech1"]
        asset1 = db_session["asset1"]
        asset2 = db_session["asset2"]

        # Unauthenticated ingest must fail closed (401)
        unauth = client.post(
            "/telemetry/ingest",
            json={"asset_id": "AST-TRF-001", "voltage_rms": 220.5},
        )
        assert unauth.status_code == status.HTTP_401_UNAUTHORIZED

        # ESP32 device key ingest (lowercase asset_id + common hardware aliases)
        resp = client.post(
            "/telemetry/ingest",
            headers={"X-Device-Key": "gridguard-esp32-dev-key-2026"},
            json={
                "asset_id": "ast-trf-001",
                "voltage": 224.3,
                "current": 7.12,
                "power": 1565.0,
                "oil_temp": 88.4,
                "load": 71.1,
                "freq": 50.01,
                "pf": 0.98,
                "source": "esp32_hardware",
            },
        )
        assert resp.status_code == status.HTTP_201_CREATED
        data = resp.json()
        assert data["ingested_count"] == 1
        assert data["readings"][0]["asset_code"] == "AST-TRF-001"
        assert data["readings"][0]["asset_pk"] == asset1.id
        assert data["readings"][0]["substation_id"] == 1
        assert data["alerts_triggered"] == 1
        assert data["alerts"][0]["rule_code"] == "HIGH_OIL_TEMP"
        assert data["alerts"][0]["severity"] == "CRITICAL"

        # Repeated critical reading deduplicates open alert rather than creating duplicates
        client.post(
            "/telemetry/ingest",
            headers={"X-Device-Key": "gridguard-esp32-dev-key-2026"},
            json={"asset_id": "ast-trf-001", "voltage_rms": 223.9, "temperature_c": 89.2},
        )
        alerts_res = client.get("/telemetry/alerts", headers=_hdr(eng1))
        assert alerts_res.status_code == 200
        assert len(alerts_res.json()) == 1
        assert alerts_res.json()[0]["metric_value"] == 89.2

        # Latest & History & Status endpoints reflect ingested hardware packets
        latest = client.get("/telemetry/latest", headers=_hdr(eng1))
        assert latest.status_code == 200
        assert latest.json()[0]["temperature_c"] == 89.2

        status_res = client.get("/telemetry/status", headers=_hdr(eng1))
        assert status_res.status_code == 200
        assert status_res.json()["total_readings"] == 2
        assert status_res.json()["critical_alerts"] == 1

        # Technician cannot acknowledge SCADA alerts (403); Engineer can (200)
        alert_id = alerts_res.json()[0]["id"]
        assert (
            client.post(f"/telemetry/alerts/{alert_id}/acknowledge", headers=_hdr(tech1)).status_code
            == status.HTTP_403_FORBIDDEN
        )
        ack_res = client.post(
            f"/telemetry/alerts/{alert_id}/acknowledge",
            headers=_hdr(eng1),
        )
        assert ack_res.status_code == 200
        assert ack_res.json()["acknowledged"] is True

        # Substation 1 scoped engineer cannot ingest telemetry for Substation 2 asset
        cross = client.post(
            "/telemetry/ingest",
            headers=_hdr(eng1),
            json={"asset_id": asset2.asset_id, "voltage_rms": 220.0},
        )
        assert cross.status_code == status.HTTP_403_FORBIDDEN

    app.dependency_overrides.clear()


def test_json_and_ndjson_file_upload_ingestion(db_session):
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        eng1 = db_session["eng1"]

        # 1. JSON array file upload
        payload_bytes = json.dumps(
            [
                {
                    "asset_id": "AST-TRF-001",
                    "voltage_rms": 221.0,
                    "current_a": 5.2,
                    "temperature_c": 52.0,
                    "frequency_hz": 50.0,
                },
                {
                    "asset_id": "AST-TRF-001",
                    "voltage_rms": 222.4,
                    "current_a": 5.8,
                    "temperature_c": 53.1,
                    "frequency_hz": 50.02,
                },
            ]
        ).encode("utf-8")
        up_res = client.post(
            "/telemetry/ingest/file",
            headers=_hdr(eng1),
            files={"file": ("bench_capture.json", payload_bytes, "application/json")},
        )
        assert up_res.status_code == status.HTTP_201_CREATED
        assert up_res.json()["ingested_count"] == 2

        # 2. NDJSON capture upload
        ndjson_bytes = (
            '{"asset_id":"AST-TRF-001","voltage_rms":225.1,"temperature_c":54.0}\n'
            '{"asset_id":"AST-TRF-001","voltage_rms":224.8,"temperature_c":54.3}\n'
        ).encode("utf-8")
        up_ndjson = client.post(
            "/telemetry/ingest/file",
            headers=_hdr(eng1),
            files={"file": ("serial_stream.ndjson", ndjson_bytes, "application/x-ndjson")},
        )
        assert up_ndjson.status_code == status.HTTP_201_CREATED
        assert up_ndjson.json()["ingested_count"] == 2

        hist = client.get("/telemetry/history?asset_code=AST-TRF-001", headers=_hdr(eng1))
        assert hist.status_code == 200
        assert len(hist.json()) == 4

    app.dependency_overrides.clear()
