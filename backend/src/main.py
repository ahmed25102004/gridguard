from contextlib import asynccontextmanager
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from backend.src.middleware.rate_limiter import RateLimitMiddleware
from backend.src.middleware.security_headers import SecurityHeadersMiddleware
from backend.src.middleware.tenant_scoping import (
    TenantScopingMiddleware,
    register_tenant_scoping_handlers,
)

from .database import Base, engine
from .routes.ai_assistant import router as ai_assistant_router
from .routes.assets import router as assets_router
from .routes.audit_logs import router as audit_logs_router
from .routes.auth import router as auth_router
from .routes.data_import import router as data_import_router
from .routes.devices import router as devices_router
from .routes.media import router as media_router
from .routes.roles import router as roles_router
from .routes.security import router as security_router
from .routes.substations import router as substations_router
from .routes.sync import router as sync_router
from .routes.telemetry import router as telemetry_router
from .routes.websockets import router as websockets_router, ws_alert_manager
from .routes.work_orders import router as work_orders_router
from .services.mqtt_ingest_worker import mqtt_worker
from .services.permission_service import PermissionService
from .workers.telemetry_ingest import telemetry_ingest_worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Ensures database tables are initialized upon startup, seeds baseline roles, and handles graceful shutdown.
    """
    try:
        # Create all defined tables in PostgreSQL/SQLite if they don't already exist
        Base.metadata.create_all(bind=engine)

        # Lightweight schema upgrade for existing local SQLite/PostgreSQL databases:
        # ensure `qa_logs.session_id` exists without wiping existing records.
        from sqlalchemy import inspect, text
        inspector = inspect(engine)
        if inspector.has_table("qa_logs"):
            qa_cols = {col["name"] for col in inspector.get_columns("qa_logs")}
            if "session_id" not in qa_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "ALTER TABLE qa_logs ADD COLUMN session_id INTEGER REFERENCES chat_sessions(id) ON DELETE CASCADE"
                        )
                    )
            if "verification_status" not in qa_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "ALTER TABLE qa_logs ADD COLUMN verification_status VARCHAR(64) NOT NULL DEFAULT 'Verified Manual Answer'"
                        )
                    )
            if "status_reason" not in qa_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text("ALTER TABLE qa_logs ADD COLUMN status_reason TEXT")
                    )
        if inspector.has_table("work_orders"):
            wo_cols = {col["name"] for col in inspector.get_columns("work_orders")}
            if "resolution_notes" not in wo_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text("ALTER TABLE work_orders ADD COLUMN resolution_notes TEXT")
                    )
        if inspector.has_table("users"):
            user_cols = {col["name"] for col in inspector.get_columns("users")}
            if "substation_id" not in user_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "ALTER TABLE users ADD COLUMN substation_id INTEGER REFERENCES substations(id) ON DELETE SET NULL"
                        )
                    )
        if inspector.has_table("telemetry_readings"):
            tr_cols = {col["name"] for col in inspector.get_columns("telemetry_readings")}
            if "sf6_pressure_bar" not in tr_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text("ALTER TABLE telemetry_readings ADD COLUMN sf6_pressure_bar FLOAT")
                    )
        if inspector.has_table("assets"):
            asset_cols = {col["name"] for col in inspector.get_columns("assets")}
            if "linked_manual_id" not in asset_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text("ALTER TABLE assets ADD COLUMN linked_manual_id VARCHAR(120)")
                    )
        if inspector.has_table("classified_vulnerability_findings"):
            vuln_cols = {
                col["name"]
                for col in inspector.get_columns("classified_vulnerability_findings")
            }
            if "confidence_score" not in vuln_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "ALTER TABLE classified_vulnerability_findings ADD COLUMN confidence_score FLOAT"
                        )
                    )
            if "retest_history" not in vuln_cols:
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "ALTER TABLE classified_vulnerability_findings ADD COLUMN retest_history JSON"
                        )
                    )

        # Automatically seed baseline roles & granular permissions idempotently
        from .database import SessionLocal
        with SessionLocal() as db:
            PermissionService.ensure_default_permissions(db)
            # Automatically seed sample substations if table is empty
            from .models.substation import Substation
            if db.query(Substation).count() == 0:
                s1 = Substation(id=1, name="Cairo North Primary", code="SUB-CAI-01", location="30.0444, 31.2357", voltage_level_kv=220.0, status="OPERATIONAL")
                s2 = Substation(id=2, name="Alexandria West Terminal", code="SUB-ALX-02", location="31.2001, 29.9187", voltage_level_kv=132.0, status="OPERATIONAL")
                db.add_all([s1, s2])
                db.commit()
    except Exception:
        # Fallback for offline testing or environments where engine is overridden
        pass
    mqtt_worker.start()
    telemetry_ingest_worker.start(
        connect_mqtt=os.getenv("MQTT_ENABLED", "false").lower() in {"1", "true", "yes"}
    )
    ws_alert_manager.start_redis_listener()
    yield
    await ws_alert_manager.stop_redis_listener()
    telemetry_ingest_worker.stop()
    mqtt_worker.stop()


# Initialize the core FastAPI application
app = FastAPI(
    title="GridGuard Core API",
    description="Smart Grid Cybersecurity & Anomaly Monitoring Platform - Core Backend",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)
app.add_middleware(TenantScopingMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RateLimitMiddleware)
# Compress sync delta pulls/pushes and large GIS asset payloads for mobile network resilience
app.add_middleware(GZipMiddleware, minimum_size=256)
register_tenant_scoping_handlers(app)

# Configure Cross-Origin Resource Sharing (CORS) for web dashboard & mobile clients
_cors_env = os.getenv("CORS_ORIGINS", "").strip()
if _cors_env:
    origins = [o.strip() for o in _cors_env.split(",") if o.strip()]
else:
    origins = [
        "http://localhost:3000",  # React / Next.js local dashboard
        "http://localhost:5173",  # Vite dev server
        "http://localhost:8080",
        "*",  # Permissive in dev to allow mobile emulator and IoT simulator connections
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount route handlers
app.include_router(auth_router)
app.include_router(roles_router)
app.include_router(security_router)
app.include_router(substations_router)
app.include_router(assets_router)

# Mount work orders & dispatch route handlers
app.include_router(work_orders_router)
app.include_router(media_router)
app.include_router(data_import_router)
app.include_router(devices_router)

# Mount Audit Logs & AI Maintenance Assistant endpoints
app.include_router(audit_logs_router)
app.include_router(ai_assistant_router)
app.include_router(telemetry_router)
app.include_router(websockets_router)
app.include_router(sync_router)
app.include_router(sync_router, prefix="/api/v1")


@app.get("/", tags=["System"])
def root():
    """Root endpoint displaying basic platform metadata."""
    return {
        "title": "GridGuard Core API",
        "status": "online",
        "docs_url": "/docs",
        "version": "1.0.0",
    }


@app.get("/health", tags=["System"])
def health_check():
    """Health probe endpoint utilized by load balancers, Docker, and Kubernetes."""
    return {
        "status": "healthy",
        "service": "GridGuard Backend",
        "version": "1.0.0",
    }
