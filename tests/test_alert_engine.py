from datetime import datetime, timedelta, timezone
import json
import time

import fakeredis
import geoalchemy2.admin.dialects.sqlite as sqlite_admin
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

# Disable SpatiaLite DDL triggers in SQLite for in-memory testing
sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.src.database import Base, get_db
from backend.src.helpers.auth import create_access_token, create_refresh_token, hash_password
from backend.src.main import app
from backend.src.models import (
    Alert,
    AlertPayload,
    AlertSeverity,
    Asset,
    Role,
    Substation,
    TelemetryReading,
    User,
)
from backend.src.routes.websockets import ws_alert_manager
from backend.src.services import alert_engine as alert_engine_mod
from backend.src.services.alert_engine import (
    ALERT_PUBSUB_CHANNEL,
    ThresholdAlertEngine,
    default_alert_engine,
)
from backend.src.workers.telemetry_ingest import TelemetryIngestionWorker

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
def isolated_redis_and_dedup(monkeypatch):
    fake_redis = fakeredis.FakeRedis(decode_responses=True)
    from backend.src.helpers import login_protection, token_blacklist

    monkeypatch.setattr(login_protection, "redis_client", fake_redis)
    monkeypatch.setattr(token_blacklist, "redis_client", fake_redis)
    monkeypatch.setattr(alert_engine_mod, "redis_client", fake_redis)
    monkeypatch.setenv("DISABLE_WS_REDIS_PUBSUB", "true")
    default_alert_engine.reset_dedup_cache()
    yield fake_redis
    default_alert_engine.reset_dedup_cache()


@pytest.fixture(scope="function")
def db_session():
    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()
    try:
        role_admin = Role(name="Admin", description="Platform Admin")
        role_eng = Role(name="Engineer", description="Substation Engineer")
        db.add_all([role_admin, role_eng])
        db.flush()

        admin_user = User(
            email="admin.ws@gridguard.io",
            full_name="Grid Admin",
            hashed_password=hash_password("AdminPass123!"),
            role_id=role_admin.id,
            is_active=True,
        )
        eng_sub1 = User(
            email="eng1.ws@gridguard.io",
            full_name="Cairo North Engineer",
            hashed_password=hash_password("EngPass123!"),
            role_id=role_eng.id,
            substation_id=1,
            is_active=True,
        )
        eng_sub2 = User(
            email="eng2.ws@gridguard.io",
            full_name="Alexandria Engineer",
            hashed_password=hash_password("EngPass123!"),
            role_id=role_eng.id,
            substation_id=2,
            is_active=True,
        )
        db.add_all([admin_user, eng_sub1, eng_sub2])
        db.flush()

        sub1 = Substation(
            id=1,
            name="Cairo North Primary",
            code="SUB-CAI-01",
            location="30.0444, 31.2357",
            voltage_level_kv=220.0,
            status="OPERATIONAL",
            created_by_id=admin_user.id,
        )
        sub2 = Substation(
            id=2,
            name="Alexandria West",
            code="SUB-ALX-02",
            location="31.2001, 29.9187",
            voltage_level_kv=132.0,
            status="OPERATIONAL",
            created_by_id=admin_user.id,
        )
        db.add_all([sub1, sub2])
        db.flush()

        trf1 = Asset(
            asset_id="AST-TRF-001",
            name="Cairo Main Transformer",
            asset_type="Transformer",
            manufacturer="ABB",
            substation_id=1,
            status="Active",
            health_score=94.0,
        )
        brk2 = Asset(
            asset_id="AST-SF6-002",
            name="Alexandria SF6 Breaker",
            asset_type="Circuit Breaker",
            manufacturer="Siemens",
            substation_id=2,
            status="Active",
            health_score=91.0,
        )
        db.add_all([trf1, brk2])
        db.commit()

        yield {
            "db": db,
            "admin": admin_user,
            "eng_sub1": eng_sub1,
            "eng_sub2": eng_sub2,
            "trf1": trf1,
            "brk2": brk2,
        }
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)


def test_threshold_rule_engine_boundaries_and_alert_payload_schema(isolated_redis_and_dedup):
    fake_redis = isolated_redis_and_dedup
    pubsub = fake_redis.pubsub()
    pubsub.subscribe(ALERT_PUBSUB_CHANNEL)
    # Consume subscribe confirmation
    pubsub.get_message(timeout=0.5)

    engine = ThresholdAlertEngine()

    # 1. Exact threshold boundaries should NOT trigger alerts (strict >, >, < limits)
    normal = engine.evaluate_packet(
        {
            "asset_id": "AST-TRF-001",
            "asset_type": "Transformer",
            "substation_id": 1,
            "temperature_c": 85.0,
            "load_percent": 90.0,
            "sf6_pressure_bar": 5.0,
            "voltage_rms": 220.0,
            "frequency_hz": 50.0,
            "health_score": 88.0,
        }
    )
    assert normal == []

    # 2. Breaching Oil Temp > 85°C, Feeder Load > 90%, SF6 Gas Pressure < 5.0 bar triggers CRITICAL alerts
    alerts = engine.evaluate_packet(
        {
            "asset_id": "AST-TRF-001",
            "asset_type": "Transformer",
            "substation_id": 1,
            "temperature_c": 86.4,
            "load_percent": 94.2,
            "sf6_pressure_bar": 4.6,
        }
    )
    assert len(alerts) == 3
    by_code = {a.rule_code: a for a in alerts}
    assert by_code["TRANSFORMER_OIL_TEMP_HIGH"].severity == AlertSeverity.CRITICAL
    assert by_code["TRANSFORMER_OIL_TEMP_HIGH"].metric_value == 86.4
    assert by_code["FEEDER_LOAD_HIGH"].severity == AlertSeverity.CRITICAL
    assert by_code["SF6_GAS_PRESSURE_LOW"].threshold == 5.0

    # Verify strict AlertPayload JSON published over Redis Pub/Sub
    published_codes = set()
    for _ in range(3):
        msg = pubsub.get_message(timeout=0.5)
        assert msg is not None and msg["type"] == "message"
        parsed = AlertPayload.model_validate_json(msg["data"])
        published_codes.add(parsed.rule_code)
    assert published_codes == {
        "TRANSFORMER_OIL_TEMP_HIGH",
        "FEEDER_LOAD_HIGH",
        "SF6_GAS_PRESSURE_LOW",
    }


def test_five_minute_alert_deduplication_window(isolated_redis_and_dedup):
    fake_now = [1000.0]
    engine = ThresholdAlertEngine(cooldown_seconds=300, clock=lambda: fake_now[0])

    breach_pkt = {
        "asset_id": "AST-TRF-001",
        "substation_id": 1,
        "temperature_c": 91.2,
    }

    # t = 1000s -> first alert triggers
    first = engine.evaluate_packet(breach_pkt, dispatch=False)
    assert len(first) == 1
    assert first[0].rule_code == "TRANSFORMER_OIL_TEMP_HIGH"

    # t = 1060s (+1 min) and t = 1299s (+4m59s) -> suppressed inside 5-minute window
    fake_now[0] = 1060.0
    assert engine.evaluate_packet(breach_pkt, dispatch=False) == []
    fake_now[0] = 1299.0
    assert engine.evaluate_packet(breach_pkt, dispatch=False) == []

    # Different metric rule on same asset triggers independently (different dedup key)
    other_rule = engine.evaluate_packet(
        {"asset_id": "AST-TRF-001", "substation_id": 1, "load_percent": 95.0},
        dispatch=False,
    )
    assert len(other_rule) == 1
    assert other_rule[0].rule_code == "FEEDER_LOAD_HIGH"

    # Different asset with same rule triggers independently
    other_asset = engine.evaluate_packet(
        {"asset_id": "AST-TRF-999", "substation_id": 1, "temperature_c": 92.0},
        dispatch=False,
    )
    assert len(other_asset) == 1

    # t = 1301s (+5m01s, past 300s cooldown) -> alert fires again
    fake_now[0] = 1301.0
    after_cooldown = engine.evaluate_packet(breach_pkt, dispatch=False)
    assert len(after_cooldown) == 1


def test_websocket_jwt_handshake_authentication(db_session):
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    eng1 = db_session["eng_sub1"]

    try:
        with TestClient(app) as client:
            # 1. Missing JWT must fail handshake
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/ws/alerts"):
                    pass

            # 2. Invalid/malformed JWT must fail handshake
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/ws/alerts?token=not-a-valid-jwt"):
                    pass

            # 3. Expired JWT must fail handshake
            expired = create_access_token(
                {"sub": eng1.email},
                expires_delta=timedelta(minutes=-5),
            )
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(f"/ws/alerts?token={expired}"):
                    pass

            # 4. Refresh token (non-access) must fail handshake
            refresh = create_refresh_token({"sub": eng1.email})
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(f"/ws/alerts?token={refresh}"):
                    pass

            # 5. Valid access JWT succeeds and receives connection_ack
            valid = create_access_token({"sub": eng1.email})
            with client.websocket_connect(f"/ws/alerts?token={valid}") as ws:
                ack = ws.receive_json()
                assert ack["type"] == "connection_ack"
                assert ack["user_email"] == eng1.email
                assert ack["substation_id"] == 1
    finally:
        app.dependency_overrides.clear()


def test_immediate_websocket_alert_dispatch_under_100ms_and_tenant_scoping(db_session):
    """
    End-to-end SLA verification:
    MQTT packet -> TelemetryIngestionWorker -> ThresholdAlertEngine -> AlertConnectionManager
    must persist readings/alerts AND deliver valid AlertPayload over WebSocket within 100ms,
    respecting substation scoping.
    """
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    eng_sub1 = db_session["eng_sub1"]
    eng_sub2 = db_session["eng_sub2"]

    token_sub1 = create_access_token({"sub": eng_sub1.email})
    token_sub2 = create_access_token({"sub": eng_sub2.email})

    worker = TelemetryIngestionWorker(
        session_factory=TestingSessionLocal,
        alert_engine=default_alert_engine,
        batch_size=50,
        flush_interval_ms=10.0,
    )
    worker.start(connect_mqtt=False)

    try:
        with TestClient(app) as client:
            with (
                client.websocket_connect(f"/ws/alerts?token={token_sub1}") as ws1,
                client.websocket_connect(f"/ws/alerts?token={token_sub2}") as ws2,
            ):
                ack1 = ws1.receive_json()
                ack2 = ws2.receive_json()
                assert ack1["type"] == "connection_ack"
                assert ack2["type"] == "connection_ack"

                # Breach on Substation 1 transformer delivered via MQTT JSON packet
                t0 = time.perf_counter()
                mqtt_payload = json.dumps(
                    {
                        "asset_id": "AST-TRF-001",
                        "temperature_c": 88.9,
                        "load_percent": 75.0,
                        "voltage_rms": 221.5,
                        "frequency_hz": 50.01,
                    }
                ).encode("utf-8")
                accepted = worker.on_mqtt_message(
                    "grid/substations/sub-cairo-north/feeders/feeder-01/assets/ast-trf-001/telemetry",
                    mqtt_payload,
                )
                assert accepted is True

                # Receive real-time WebSocket alert on Substation 1 client and measure latency
                raw_alert = ws1.receive_text()
                dispatch_latency_ms = (time.perf_counter() - t0) * 1000.0
                parsed_alert = AlertPayload.model_validate_json(raw_alert)

                assert parsed_alert.asset_id == "AST-TRF-001"
                assert parsed_alert.substation_id == 1
                assert parsed_alert.rule_code == "TRANSFORMER_OIL_TEMP_HIGH"
                assert parsed_alert.severity == AlertSeverity.CRITICAL
                assert parsed_alert.metric_value == 88.9
                assert dispatch_latency_ms < 100.0, (
                    f"WebSocket dispatch exceeded 100ms SLA: {dispatch_latency_ms:.2f}ms"
                )

                # Breach on Substation 2 SF6 breaker -> delivered to ws2 within 100ms
                t1 = time.perf_counter()
                sf6_payload = json.dumps(
                    {
                        "asset_id": "AST-SF6-002",
                        "sf6_pressure_bar": 4.4,
                    }
                ).encode("utf-8")
                worker.on_mqtt_message(
                    "grid/substations/sub-alex-west/feeders/feeder-02/assets/ast-sf6-002/telemetry",
                    sf6_payload,
                )
                raw_sf6 = ws2.receive_text()
                sf6_latency_ms = (time.perf_counter() - t1) * 1000.0
                parsed_sf6 = AlertPayload.model_validate_json(raw_sf6)

                assert parsed_sf6.asset_id == "AST-SF6-002"
                assert parsed_sf6.substation_id == 2
                assert parsed_sf6.rule_code == "SF6_GAS_PRESSURE_LOW"
                assert parsed_sf6.metric_value == 4.4
                assert sf6_latency_ms < 100.0, (
                    f"SF6 WebSocket dispatch exceeded 100ms SLA: {sf6_latency_ms:.2f}ms"
                )

                worker.flush_now()

        # Verify persisted records in database
        db = TestingSessionLocal()
        try:
            reading_count = db.query(func.count(TelemetryReading.id)).scalar()
            alert_count = db.query(func.count(Alert.id)).scalar()
            assert reading_count == 2
            assert alert_count == 2
        finally:
            db.close()
    finally:
        worker.stop()
        ws_alert_manager._clients.clear()
        app.dependency_overrides.clear()


def test_worker_high_throughput_batch_ingestion_exceeds_500_msgs_per_sec(db_session):
    """
    Load test verifying TelemetryIngestionWorker sustains >= 500 messages/sec
    with true batch database insertion and zero dropped packets.
    """
    total_messages = 1000
    engine = ThresholdAlertEngine(cooldown_seconds=300)
    worker = TelemetryIngestionWorker(
        session_factory=TestingSessionLocal,
        alert_engine=engine,
        batch_size=250,
        flush_interval_ms=10.0,
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    packets = [
        {
            "asset_id": "AST-TRF-001" if i % 2 == 0 else "AST-SF6-002",
            "voltage_rms": 220.0 + (i % 10) * 0.1,
            "current_a": 12.5,
            "temperature_c": 91.0 if i == 0 else 58.0,
            "load_percent": 68.0,
            "frequency_hz": 50.0,
            "sf6_pressure_bar": 4.5 if i == 1 else 6.2,
            "timestamp": now_iso,
        }
        for i in range(total_messages)
    ]

    worker.start(connect_mqtt=False)
    try:
        t0 = time.perf_counter()
        accepted = worker.enqueue_batch(packets)
        assert accepted == total_messages
        worker.flush_now(timeout=5.0)
        elapsed_sec = time.perf_counter() - t0
    finally:
        worker.stop()

    throughput = total_messages / max(elapsed_sec, 1e-6)
    metrics = worker.get_metrics()

    assert metrics["messages_persisted"] == total_messages
    assert metrics["dropped_messages"] == 0
    assert metrics["errors"] == 0
    # Batch insertion should commit far fewer batches than individual message count
    assert metrics["batches_committed"] <= 10
    assert metrics["alerts_emitted"] == 2
    assert throughput >= 500.0, (
        f"Worker throughput {throughput:.1f} msg/s is below 500 msg/s SLA "
        f"(elapsed={elapsed_sec:.3f}s)"
    )

    db = TestingSessionLocal()
    try:
        assert db.query(func.count(TelemetryReading.id)).scalar() == total_messages
        assert db.query(func.count(Alert.id)).scalar() == 2
    finally:
        db.close()



def test_live_alerts_rest_listing_and_acknowledge_rbac(db_session):
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    db = db_session["db"]
    admin_user = db_session["admin"]
    eng_sub1 = db_session["eng_sub1"]
    eng_sub2 = db_session["eng_sub2"]

    role_tech = Role(name="Technician", description="Field Tech")
    db.add(role_tech)
    db.flush()
    tech1 = User(
        email="tech1.ws@gridguard.io",
        full_name="Tech 1",
        hashed_password=hash_password("TechPass123!"),
        role_id=role_tech.id,
        substation_id=1,
        is_active=True,
    )
    db.add(tech1)
    db.commit()

    # Persist 2 threshold alerts (Substation 1 + Substation 2) via ThresholdAlertEngine
    engine = ThresholdAlertEngine(cooldown_seconds=300)
    emitted = engine.evaluate_batch(
        [
            {"asset_id": "AST-TRF-001", "substation_id": 1, "temperature_c": 91.5},
            {"asset_id": "AST-SF6-002", "substation_id": 2, "sf6_pressure_bar": 4.2},
        ],
        db=db,
        commit=True,
        dispatch=False,
    )
    assert len(emitted) == 2
    sub1_uid = next(a.alert_uid for a in emitted if a.substation_id == 1)
    sub2_uid = next(a.alert_uid for a in emitted if a.substation_id == 2)

    tok_admin = create_access_token({"sub": admin_user.email})
    tok_eng1 = create_access_token({"sub": eng_sub1.email})
    tok_eng2 = create_access_token({"sub": eng_sub2.email})
    tok_tech = create_access_token({"sub": tech1.email})

    try:
        with TestClient(app) as client:
            # Substation 1 engineer sees only Substation 1 alerts; Admin sees both
            res_eng1 = client.get("/alerts/live", headers={"Authorization": f"Bearer {tok_eng1}"})
            assert res_eng1.status_code == 200
            assert [a["asset_id"] for a in res_eng1.json()] == ["AST-TRF-001"]

            res_admin = client.get("/alerts/live", headers={"Authorization": f"Bearer {tok_admin}"})
            assert res_admin.status_code == 200
            assert len(res_admin.json()) == 2

            # Technician cannot acknowledge alerts (403)
            res_tech_ack = client.post(
                f"/alerts/live/{sub1_uid}/acknowledge",
                headers={"Authorization": f"Bearer {tok_tech}"},
            )
            assert res_tech_ack.status_code == 403

            # Cross-substation Engineer cannot acknowledge Substation 1 alert (403)
            res_cross = client.post(
                f"/alerts/live/{sub1_uid}/acknowledge",
                headers={"Authorization": f"Bearer {tok_eng2}"},
            )
            assert res_cross.status_code == 403

            # Assigned Engineer acknowledges Substation 1 alert + WS broadcasts ALERT_ACKNOWLEDGED
            with client.websocket_connect(f"/ws/alerts?token={tok_eng1}") as ws:
                ack_frame = ws.receive_json()
                assert ack_frame["type"] == "connection_ack"

                res_ok = client.post(
                    f"/alerts/live/{sub1_uid}/acknowledge",
                    headers={"Authorization": f"Bearer {tok_eng1}"},
                )
                assert res_ok.status_code == 200
                body = res_ok.json()
                assert body["acknowledged"] is True
                assert body["status"] == "ACKNOWLEDGED"

                ws_ack_evt = AlertPayload.model_validate_json(ws.receive_text())
                assert ws_ack_evt.event_type == "ALERT_ACKNOWLEDGED"
                assert ws_ack_evt.alert_uid == sub1_uid
                assert ws_ack_evt.acknowledged is True

            # Refreshing active alerts omits acknowledged alert; include_acknowledged=true returns it
            after_ack = client.get("/alerts/live", headers={"Authorization": f"Bearer {tok_eng1}"})
            assert after_ack.status_code == 200
            assert after_ack.json() == []

            with_ack = client.get(
                "/alerts/live?include_acknowledged=true",
                headers={"Authorization": f"Bearer {tok_eng1}"},
            )
            assert with_ack.status_code == 200
            assert len(with_ack.json()) == 1
            assert with_ack.json()[0]["alert_uid"] == sub1_uid
            assert sub2_uid  # verify generated cleanly
    finally:
        ws_alert_manager._clients.clear()
        app.dependency_overrides.clear()
