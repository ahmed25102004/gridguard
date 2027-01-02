import io
import json
import logging
import os
import shutil
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional
import pymupdf
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import settings
from .embeddings.embedder import chunk_text_by_page, get_embedder
from .extraction import (
    extract_document_manufacturer,
    extract_page_content_and_media,
    extract_page_metadata,
)
from .prompts.qa_prompt import (
    generate_grounded_answer,
    get_genai_client,
    resolve_search_query_and_language,
)
from .rag.citation_engine import calibrate_hybrid_similarity
from .rag.hybrid_search import HybridRetriever
from .rag.ingestion_registry import IngestionRegistry
from .rag.ingestion_worker import run_manual_ingestion_pipeline
from .rag.llm_router import get_llm_router
from .rag.metadata_normalizer import (
    normalize_asset_category,
    normalize_filter_field,
    normalize_manufacturer,
)
from .rag.provenance_tracker import ProvenanceTracker
from .rag.query_understanding import understand_query
from .rag.relevance_validator import VerificationStatus, validate_retrieval_relevance
from .rag.telemetry_sanity import check_telemetry_sanity
from .schemas.document import (
    AsyncIngestResponse,
    Citation,
    IngestResponse,
    IngestionJobStatusResponse,
    OutcomeCategory,
    QueryRequest,
    QueryResponse,
)
from .vector_store import VectorStoreManager, get_vector_store
from .routes.analytics import analytics_router, AnalyticsEngineManager
from .routes.predictive import predictive_router, PredictiveEngineManager
from .routes.inference import inference_router, InferenceEngineManager
from .routes.drift import drift_router
from .routes.retraining import retraining_router

logger = logging.getLogger("gridguard.ai_service")

_runtime_lock_state = {
    "store_key": None,
    "chunk_count": -1,
    "retriever": None,
    "tracker": ProvenanceTracker(verify_excerpt_in_page=True),
    "registry_path": None,
    "registry": None,
}


def get_ingestion_registry(vstore: Optional[VectorStoreManager] = None) -> IngestionRegistry:
    """Return persistent SQLite ingestion registry co-located with the active ChromaDB store."""
    active_vstore = vstore or get_vector_store()
    db_path = os.path.join(str(active_vstore.persist_directory), "rag_registry.db")
    if _runtime_lock_state["registry"] is None or _runtime_lock_state["registry_path"] != db_path:
        reg = IngestionRegistry(db_path=db_path)
        try:
            reg.sync_from_vector_store(active_vstore)
        except Exception as exc:
            logger.warning("Registry sync from vector store skipped: %s", exc)
        _runtime_lock_state["registry"] = reg
        _runtime_lock_state["registry_path"] = db_path
    return _runtime_lock_state["registry"]


def _sync_rag_runtime(vstore: VectorStoreManager, force: bool = False):
    """
    Keep cached HybridRetriever and ProvenanceTracker (with excerpt verification)
    in sync with the active VectorStoreManager, including isolated pytest stores.
    """
    store_key = (str(vstore.persist_directory), str(vstore.collection_name))
    current_count = vstore.count()
    if (
        force
        or _runtime_lock_state["store_key"] != store_key
        or _runtime_lock_state["chunk_count"] != current_count
        or _runtime_lock_state["retriever"] is None
    ):
        tracker = ProvenanceTracker(verify_excerpt_in_page=True)
        tracker.register_from_vector_store(vstore, include_page_texts=True)
        retriever = HybridRetriever(vector_store=vstore, auto_sync_bm25=True)
        _runtime_lock_state["store_key"] = store_key
        _runtime_lock_state["chunk_count"] = current_count
        _runtime_lock_state["retriever"] = retriever
        _runtime_lock_state["tracker"] = tracker
    return _runtime_lock_state["retriever"], _runtime_lock_state["tracker"]


def get_provenance_tracker() -> ProvenanceTracker:
    """Return shared OEM document page index tracker synced with active vector store."""
    _, tracker = _sync_rag_runtime(get_vector_store())
    return tracker


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Initializes vector store on startup and ensures persistence and data directories exist.
    Warms up analytical engines (MTTR, failure distribution, weather impact).
    """
    os.makedirs(settings.CHROMA_PERSIST_DIR, exist_ok=True)
    os.makedirs(settings.MANUALS_DIR, exist_ok=True)
    os.makedirs(settings.IMAGES_DIR, exist_ok=True)
    # Warm up vector store, ONNX embedder, hybrid BM25+dense retriever, and OEM registry
    vstore = get_vector_store()
    try:
        vstore.embedder.embed_query("transformer warmup")
    except Exception:
        pass
    if settings.GEMINI_API_KEY:
        try:
            get_genai_client()
        except Exception:
            pass
    _sync_rag_runtime(vstore, force=True)
    try:
        reg = get_ingestion_registry(vstore)
        for m in reg.list_manuals():
            if m.get("status") != "indexed" or int(m.get("embedded_chunk_count") or 0) == 0:
                logger.warning(
                    "RAG STARTUP WARNING: manual '%s' status=%s chunks=%s embedded=%s error=%s",
                    m.get("manual_id"),
                    m.get("status"),
                    m.get("chunk_count"),
                    m.get("embedded_chunk_count"),
                    m.get("last_error"),
                )
    except Exception as exc:
        logger.warning("Startup RAG health check skipped: %s", exc)
    # Warm up tabular ML analytics engines for sub-50ms responses
    try:
        AnalyticsEngineManager.warm_up()
    except Exception:
        pass
    # Warm up Isolation Forest anomaly detector & Synergy Bridge (<20ms / <1.5s)
    try:
        PredictiveEngineManager.warm_up()
    except Exception:
        pass
    # Warm up ONNX Runtime tabular inference sessions (<10ms single / <500ms per 1000 batch)
    try:
        InferenceEngineManager.warm_up()
    except Exception:
        pass
    yield


app = FastAPI(
    title=settings.SERVICE_NAME,
    description="Smart Grid Asset Platform - AI & RAG Engine for Substation Equipment Documentation",
    version=settings.SERVICE_VERSION,
    lifespan=lifespan,
)

# Register analytics router (Sprint 3: Outage MTTR & Failure Distributions)
# Supports both direct path (/analytics/...) and versioned API path (/api/v1/analytics/...)
app.include_router(analytics_router)
app.include_router(analytics_router, prefix="/api/v1")

# Register predictive anomaly detection & Synergy Bridge router (Sprint 5)
app.include_router(predictive_router)
app.include_router(predictive_router, prefix="/api/v1")

# Register low-latency ONNX Tabular ML inference router (Sprint 6)
app.include_router(inference_router)
app.include_router(inference_router, prefix="/api/v1")

# Register Data & Concept Drift Monitoring router (Sprint 7)
app.include_router(drift_router)
app.include_router(drift_router, prefix="/api/v1")

# Register Automated ML Retraining Pipeline & Model Registry router (Sprint 8)
app.include_router(retraining_router)
app.include_router(retraining_router, prefix="/api/v1")

# Static file mount for extracted equipment diagrams and images
os.makedirs(settings.IMAGES_DIR, exist_ok=True)
app.mount("/images", StaticFiles(directory=settings.IMAGES_DIR), name="images")

# CORS configuration allowing dashboard and client connections
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["System"])
def health_check():
    """
    Liveness and readiness probe for Docker and Kubernetes orchestration.
    Includes RAG index warnings if any manual has 0 embedded chunks or failed ingestion.
    """
    vstore = get_vector_store()
    reg = get_ingestion_registry(vstore)
    manuals = reg.list_manuals()
    warnings = [
        f"Manual '{m['manual_id']}' status={m['status']} (embedded={m['embedded_chunk_count']}/{m['chunk_count']})"
        for m in manuals
        if m.get("status") != "indexed" or int(m.get("embedded_chunk_count") or 0) <= 0
    ]
    return {
        "status": "healthy",
        "service": settings.SERVICE_NAME,
        "version": settings.SERVICE_VERSION,
        "chroma_collection": settings.CHROMA_COLLECTION_NAME,
        "total_chunks_indexed": vstore.count(),
        "manuals_registered": len(manuals),
        "warnings": warnings,
    }


def _on_ingest_complete_sync(vstore: VectorStoreManager) -> None:
    _sync_rag_runtime(vstore, force=True)
    get_llm_router().invalidate_cache()


@app.post(
    "/ingest/manual",
    response_model=IngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest Substation Equipment PDF Manual (Synchronous)",
    tags=["Ingestion"],
)
async def ingest_manual(
    file: UploadFile = File(..., description="PDF manual or datasheet file (ABB, Siemens, Schneider Electric)"),
    manual_id: str = Form(..., description="Unique equipment manual identifier (e.g. ABB_RELION_670)"),
    asset_type: str = Form(..., description="Type of substation asset (e.g. Protective Relay, Circuit Breaker)"),
    manufacturer: str = Form(..., description="Manufacturer (e.g. ABB, Siemens, Schneider Electric)"),
    version: Optional[str] = Form(default=None, description="Document revision or release version"),
):
    """
    Synchronously ingest and index a PDF manual with observable registry state,
    idempotent re-indexing (replacing old chunks cleanly), cover-page manufacturer
    detection (never filename), and per-page low-text OCR fallback.
    """
    filename = file.filename or "manual.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid file format: '{filename}'. Only PDF documents (.pdf) are supported.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded PDF file is empty (0 bytes).",
        )

    vstore = get_vector_store()
    registry = get_ingestion_registry(vstore)
    job = registry.create_job(
        manual_id=manual_id.strip(),
        document_name=filename,
        manufacturer=manufacturer.strip(),
        asset_category=asset_type.strip(),
        revision=version.strip() if version else None,
    )

    try:
        result = run_manual_ingestion_pipeline(
            content=content,
            filename=filename,
            manual_id=manual_id.strip(),
            asset_type=asset_type.strip(),
            manufacturer=manufacturer.strip(),
            version=version,
            vstore=vstore,
            registry=registry,
            job_id=job["job_id"],
            on_complete_sync=_on_ingest_complete_sync,
        )
    except ValueError as exc:
        msg = str(exc)
        code = (
            status.HTTP_422_UNPROCESSABLE_ENTITY
            if "No readable textual content" in msg
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=code, detail=msg) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Manual ingestion failed: {exc}",
        ) from exc

    return IngestResponse(
        status="success",
        manual_id=result["manual_id"],
        document_name=result["document_name"],
        asset_type=result["asset_type"],
        manufacturer=result["manufacturer"],
        total_pages=result["total_pages"],
        chunks_ingested=result["chunks_ingested"],
        images_extracted=result["images_extracted"],
        tables_extracted=result["tables_extracted"],
        saved_file_path=result["saved_file_path"],
        job_id=result["job_id"],
        low_text_pages=result["low_text_pages"],
        duration_ms=result["duration_ms"],
        message=result["message"],
    )


@app.post(
    "/ingest/manual/async",
    response_model=AsyncIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue Large PDF Manual for Non-Blocking Background Ingestion",
    tags=["Ingestion"],
)
async def ingest_manual_async(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    manual_id: str = Form(...),
    asset_type: str = Form(...),
    manufacturer: str = Form(...),
    version: Optional[str] = Form(default=None),
):
    """
    Accepts large OEM manuals (200+ pages, 20+ MB) immediately (HTTP 202) and runs
    parsing -> chunking -> batched embedding in the background with live job progress.
    """
    filename = file.filename or "manual.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid file format: '{filename}'. Only PDF documents (.pdf) are supported.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded PDF file is empty (0 bytes).",
        )

    vstore = get_vector_store()
    registry = get_ingestion_registry(vstore)
    job = registry.create_job(
        manual_id=manual_id.strip(),
        document_name=filename,
        manufacturer=manufacturer.strip(),
        asset_category=asset_type.strip(),
        revision=version.strip() if version else None,
    )

    def _run_bg() -> None:
        try:
            run_manual_ingestion_pipeline(
                content=content,
                filename=filename,
                manual_id=manual_id.strip(),
                asset_type=asset_type.strip(),
                manufacturer=manufacturer.strip(),
                version=version,
                vstore=vstore,
                registry=registry,
                job_id=job["job_id"],
                on_complete_sync=_on_ingest_complete_sync,
            )
        except Exception as exc:
            logger.error("Background ingestion job %s failed: %s", job["job_id"], exc)

    background_tasks.add_task(_run_bg)

    return AsyncIngestResponse(
        job_id=job["job_id"],
        manual_id=manual_id.strip(),
        document_name=filename,
        status="queued",
        message=f"Queued '{filename}' for background indexing (job {job['job_id']}). Poll /ingest/jobs/{job['job_id']} for live status.",
    )


@app.get(
    "/ingest/jobs/{job_id}",
    response_model=IngestionJobStatusResponse,
    summary="Poll Live PDF Manual Ingestion Job Status",
    tags=["Ingestion"],
)
def get_ingestion_job_status(job_id: str):
    vstore = get_vector_store()
    registry = get_ingestion_registry(vstore)
    job = registry.get_job(job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ingestion job '{job_id}' not found.",
        )
    return IngestionJobStatusResponse(**job)


@app.get(
    "/ingest/jobs",
    summary="List Recent PDF Ingestion Jobs",
    tags=["Ingestion"],
)
def list_ingestion_jobs(limit: int = 30):
    vstore = get_vector_store()
    registry = get_ingestion_registry(vstore)
    return {"jobs": registry.list_jobs(limit=limit)}


@app.get(
    "/rag/health",
    summary="Operator RAG Health & Index Integrity Diagnostics",
    tags=["RAG Query"],
)
@app.get(
    "/api/v1/rag/health",
    summary="Operator RAG Health & Index Integrity Diagnostics (v1)",
    tags=["RAG Query"],
)
def rag_health_report():
    vstore = get_vector_store()
    registry = get_ingestion_registry(vstore)
    registry.sync_from_vector_store(vstore)
    manuals = registry.list_manuals()
    col_meta = getattr(vstore.collection, "metadata", None) or {}
    embedder_model = getattr(vstore.embedder, "model_id", type(vstore.embedder).__name__)
    embedder_dim = getattr(vstore.embedder, "dimension", None)

    warnings: List[str] = []
    if not manuals:
        warnings.append("No OEM PDF manuals are indexed in the vector store.")
    for m in manuals:
        if m["status"] == "failed":
            warnings.append(f"Manual '{m['manual_id']}' failed ingestion: {m.get('last_error') or 'unknown error'}")
        elif m["status"] != "indexed":
            warnings.append(f"Manual '{m['manual_id']}' is currently in state '{m['status']}'.")
        elif int(m.get("embedded_chunk_count") or 0) <= 0:
            warnings.append(f"Manual '{m['manual_id']}' has 0 embedded chunks.")
        elif int(m.get("embedded_chunk_count") or 0) != int(m.get("chunk_count") or 0):
            warnings.append(
                f"Manual '{m['manual_id']}' partially embedded ({m['embedded_chunk_count']}/{m['chunk_count']})."
            )

    indexed_dim = col_meta.get("embedding_dimension")
    dim_match = indexed_dim is None or embedder_dim is None or int(indexed_dim) == int(embedder_dim)
    if not dim_match:
        warnings.append(
            f"Embedding dimension mismatch: collection={indexed_dim}, active embedder={embedder_dim}."
        )

    return {
        "status": "healthy" if not warnings else "degraded",
        "total_chunks_in_store": vstore.count(),
        "manuals_total": len(manuals),
        "manuals_indexed": sum(1 for m in manuals if m["status"] == "indexed" and m["embedded_chunk_count"] > 0),
        "manuals_failed": sum(1 for m in manuals if m["status"] == "failed"),
        "manuals_pending": sum(1 for m in manuals if m["status"] in {"queued", "parsing", "chunking", "embedding"}),
        "embedding_config": {
            "provider": settings.EMBEDDING_PROVIDER,
            "query_model": embedder_model,
            "query_dimension": embedder_dim,
            "collection_model": col_meta.get("embedding_model"),
            "collection_dimension": indexed_dim,
            "dimension_match": dim_match,
        },
        "warnings": warnings,
        "manuals": manuals,
        "recent_jobs": registry.list_jobs(limit=15),
    }


@app.get(
    "/manuals",
    summary="List Archived Manuals & Catalogs",
    tags=["Ingestion"],
)
def list_archived_manuals():
    """
    List all archived PDF manuals and datasheets stored in the data directory.
    """
    if not os.path.exists(settings.MANUALS_DIR):
        return {"manuals": [], "count": 0}

    files = []
    for f in os.listdir(settings.MANUALS_DIR):
        if f.lower().endswith(".pdf"):
            f_path = os.path.join(settings.MANUALS_DIR, f)
            stats = os.stat(f_path)
            files.append({
                "filename": f,
                "size_bytes": stats.st_size,
                "last_modified": stats.st_mtime,
                "path": f_path,
            })
    return {"manuals": files, "count": len(files)}


def _normalize_filter_value(field: str, value: str) -> str:
    """Unified write-time & filter-time normalizer for manufacturer and asset category."""
    return normalize_filter_field(field, value)


def _build_filter_cascade(
    manual_id: Optional[str],
    manufacturer: Optional[str],
    asset_type: Optional[str],
) -> List[tuple[str, Optional[Dict[str, str]], str]]:
    """
    4-tier preference-with-fallback scope cascade:
      1. linked_manual (exact manual_id)
      2. manufacturer_and_category (manufacturer + asset_type, plus content_manufacturer variant)
      3. category_only (asset_type)
      4. all_manuals (unrestricted)
    """
    tiers: List[tuple[str, Optional[Dict[str, str]], str]] = []
    seen: set[str] = set()

    def _add(name: str, flt: Optional[Dict[str, str]], desc: str) -> None:
        key = json.dumps(flt or {}, sort_keys=True)
        if key not in seen:
            seen.add(key)
            tiers.append((name, flt, desc))

    if manual_id:
        _add("linked_manual", {"manual_id": manual_id}, f"linked manual '{manual_id}'")
    if manufacturer and asset_type:
        _add(
            "manufacturer_and_category",
            {"manufacturer": manufacturer, "asset_type": asset_type},
            f"{manufacturer} / {asset_type} manuals",
        )
        _add(
            "manufacturer_and_category",
            {"content_manufacturer": manufacturer, "asset_type": asset_type},
            f"{manufacturer} (cover-verified) / {asset_type} manuals",
        )
    elif manufacturer:
        _add("manufacturer_only", {"manufacturer": manufacturer}, f"{manufacturer} manuals")
    if asset_type:
        _add("category_only", {"asset_type": asset_type}, f"all {asset_type} manuals (category fallback)")
    _add("all_manuals", None, "all indexed manuals (full knowledge base)")
    return tiers


@app.post(
    "/query",
    response_model=QueryResponse,
    summary="Query Grounded Substation Knowledge Base",
    tags=["RAG Query"],
)
def query_knowledge_base(request: QueryRequest):
    """
    Query the ingested equipment manuals via:
      1. Telemetry physics sanity checks (if live asset_context supplied)
      2. Ingestion registry check (detects INGESTION_PENDING / INGESTION_FAILED / NO_MANUAL_AVAILABLE)
      3. Keyword-query rewriting & multi-part decomposition
      4. 4-Tier Preference-with-Fallback Hybrid Search (Vector + BM25 RRF + Neighbor Expansion + Reranking)
      5. Self-explaining outcomes (ANSWERED | NO_MANUAL_AVAILABLE | NOT_IN_MANUAL | INGESTION_PENDING | INGESTION_FAILED)
      6. Per-turn observability debug trace
    """
    t_req0 = time.perf_counter()
    stage_latencies: Dict[str, float] = {}
    vstore = get_vector_store()
    registry = get_ingestion_registry(vstore)
    total_store_chunks = vstore.count()

    # 1. Normalize filter metadata consistently
    norm_manual_id = request.manual_id.strip() if request.manual_id else None
    norm_manufacturer = _normalize_filter_value("manufacturer", request.manufacturer) if request.manufacturer else None
    norm_asset_type = _normalize_filter_value("asset_type", request.asset_type) if request.asset_type else None

    filter_dict: Dict[str, str] = {}
    if norm_manual_id:
        filter_dict["manual_id"] = norm_manual_id
    if norm_manufacturer:
        filter_dict["manufacturer"] = norm_manufacturer
    if norm_asset_type:
        filter_dict["asset_type"] = norm_asset_type

    # 2. Telemetry physics sanity check if live asset_context was provided
    asset_ctx = request.asset_context or {}
    telemetry_warnings = check_telemetry_sanity(
        asset_code=asset_ctx.get("asset_code"),
        asset_type=asset_ctx.get("asset_type") or request.asset_type,
        capacity_kva=asset_ctx.get("capacity_kva"),
        voltage_rating_kv=asset_ctx.get("voltage_rating_kv"),
        telemetry=asset_ctx.get("telemetry"),
    )

    # 3. Check ingestion registry for explicit INGESTION_PENDING / INGESTION_FAILED before refusing
    manuals_list = registry.list_manuals()
    target_manual_rec = registry.get_manual(norm_manual_id) if norm_manual_id else None
    if target_manual_rec is None and (norm_manufacturer or norm_asset_type):
        for m in manuals_list:
            m_mfr = normalize_manufacturer(m.get("manufacturer"))
            m_cat = normalize_asset_category(m.get("asset_category"))
            if (not norm_manufacturer or m_mfr == norm_manufacturer) and (
                not norm_asset_type or m_cat == norm_asset_type
            ):
                if m.get("status") in {"queued", "parsing", "chunking", "embedding", "failed"}:
                    target_manual_rec = m
                    break

    if target_manual_rec and target_manual_rec.get("status") in {"queued", "parsing", "chunking", "embedding"}:
        st = target_manual_rec["status"]
        emb = int(target_manual_rec.get("embedded_chunk_count") or 0)
        tot = int(target_manual_rec.get("chunk_count") or 0)
        msg = (
            f"Manual '{target_manual_rec['manual_id']}' is currently being indexed "
            f"(stage: {st}, {emb}/{tot} chunks embedded). Please retry in a few seconds."
        )
        return QueryResponse(
            query=request.query,
            answer=msg,
            citations=[],
            images=[],
            is_grounded=False,
            outcome_category=OutcomeCategory.INGESTION_PENDING.value,
            verification_status=VerificationStatus.RETRIEVAL_FAILED.value,
            status_reason=msg,
            scope_used="linked_manual" if norm_manual_id else "manufacturer_and_category",
            scope_explanation=f"Manual '{target_manual_rec['manual_id']}' ingestion is still in progress ({st}).",
            telemetry_warnings=telemetry_warnings,
            debug_trace={
                "query": request.query,
                "outcome_category": OutcomeCategory.INGESTION_PENDING.value,
                "manual_status": target_manual_rec,
                "candidates_before_filter": total_store_chunks,
                "candidates_after_filter": 0,
            },
            max_similarity=0.0,
        )

    if target_manual_rec and target_manual_rec.get("status") == "failed" and norm_manual_id:
        err = target_manual_rec.get("last_error") or "Unknown ingestion error"
        msg = (
            f"Manual '{target_manual_rec['manual_id']}' failed during ingestion: {err}. "
            "Please re-upload the PDF from the OEM Knowledge Base."
        )
        return QueryResponse(
            query=request.query,
            answer=msg,
            citations=[],
            images=[],
            is_grounded=False,
            outcome_category=OutcomeCategory.INGESTION_FAILED.value,
            verification_status=VerificationStatus.RETRIEVAL_FAILED.value,
            status_reason=msg,
            scope_used="linked_manual",
            scope_explanation=f"Linked manual '{target_manual_rec['manual_id']}' failed ingestion.",
            telemetry_warnings=telemetry_warnings,
            debug_trace={
                "query": request.query,
                "outcome_category": OutcomeCategory.INGESTION_FAILED.value,
                "manual_status": target_manual_rec,
                "candidates_before_filter": total_store_chunks,
                "candidates_after_filter": 0,
            },
            max_similarity=0.0,
        )

    # 4. Empty store -> explicit NO_MANUAL_AVAILABLE
    if total_store_chunks == 0:
        scope_label = " / ".join(p for p in (norm_manufacturer, norm_asset_type) if p) or "this substation"
        msg = (
            f"No manual is indexed for {scope_label}. "
            "Upload an OEM PDF manual in the OEM Knowledge Base or link this asset to an existing manual."
        )
        return QueryResponse(
            query=request.query,
            answer=msg,
            citations=[],
            images=[],
            is_grounded=False,
            outcome_category=OutcomeCategory.NO_MANUAL_AVAILABLE.value,
            verification_status=VerificationStatus.RETRIEVAL_FAILED.value,
            status_reason=msg,
            scope_used="none",
            scope_explanation="Vector store contains 0 indexed manual chunks.",
            telemetry_warnings=telemetry_warnings,
            debug_trace={
                "query": request.query,
                "outcome_category": OutcomeCategory.NO_MANUAL_AVAILABLE.value,
                "candidates_before_filter": 0,
                "candidates_after_filter": 0,
            },
            max_similarity=0.0,
        )

    # Semantic cache lookup (cosine similarity > 0.96) preserving verbatim verified citations
    llm_router = get_llm_router()
    cache_eligible = not (request.previous_query and request.previous_query.strip()) and not telemetry_warnings
    if cache_eligible and total_store_chunks > 0:
        cache_hit = llm_router.lookup_cache(
            request.query,
            manual_id=norm_manual_id,
            manufacturer=norm_manufacturer,
            asset_type=norm_asset_type,
            language=request.language,
        )
        if cache_hit is not None:
            cached_resp = QueryResponse.model_validate(cache_hit.response)
            cached_resp.telemetry_warnings = telemetry_warnings
            return cached_resp

    # 5. Query Understanding + Keyword Rewriting + Asset Context Enrichment
    t_qu0 = time.perf_counter()
    qu = understand_query(
        query=request.query,
        previous_query=request.previous_query,
        language=request.language,
        manufacturer=norm_manufacturer,
        asset_type=norm_asset_type,
    )
    search_query = qu.primary_search_query or request.query
    # Enrich retrieval query with active alert keywords from asset_context if query is short/keyword-like
    active_alerts = asset_ctx.get("active_alerts") or []
    if active_alerts and len(request.query.split()) <= 6:
        alert_terms = " ".join(str(a) for a in active_alerts[:2]).strip()
        if alert_terms and alert_terms.lower() not in search_query.lower():
            search_query = f"{search_query} {alert_terms}".strip()
    output_language = qu.language
    stage_latencies["query_understanding_ms"] = round((time.perf_counter() - t_qu0) * 1000.0, 2)

    retriever, tracker = _sync_rag_runtime(vstore)
    t_ret0 = time.perf_counter()

    filter_cascade = _build_filter_cascade(norm_manual_id, norm_manufacturer, norm_asset_type)
    cascade_log: List[Dict[str, Any]] = []
    chosen_scope = "all_manuals"
    chosen_scope_desc = "all indexed manuals"
    chosen_relevant_hits: List[Any] = []
    chosen_raw_hits: List[Any] = []
    chosen_relevance_report = None
    best_non_relevant_hits: List[Any] = []
    best_non_relevant_report = None
    best_non_relevant_scope = ("all_manuals", "all indexed manuals")
    had_raw_candidates = False

    def _search_tier(active_q: str, active_filter: Optional[Dict[str, str]]):
        effective_filter = dict(active_filter) if active_filter else {}
        if qu.requested_page is not None:
            effective_filter["page_num"] = qu.requested_page

        is_table_or_multi = bool(qu.requests_table or qu.decomposed_subqueries)
        effective_top_k = max(request.top_k, 12 if is_table_or_multi else 8)

        if qu.decomposed_subqueries:
            res = retriever.search_multi_query(
                queries=[active_q, *qu.decomposed_subqueries],
                top_k=effective_top_k,
                filter_dict=effective_filter if effective_filter else None,
                candidate_multiplier=4,
            )
        else:
            res = retriever.search(
                query=active_q,
                top_k=effective_top_k,
                filter_dict=effective_filter if effective_filter else None,
                candidate_multiplier=4,
            )

        candidates = (
            retriever.expand_neighbor_chunks(
                res.results,
                window=1,
                include_page_tables=True,
                max_total=12,
            )
            if (is_table_or_multi and res.results)
            else res.results
        )
        if not candidates:
            return [], [], None

        reranked = retriever.rerank_for_intent(
            candidates,
            qu,
            min_relevance_score=settings.RELEVANCE_THRESHOLD,
        )
        if qu.requests_table or qu.requested_page is not None:
            req_sec = (qu.requested_section or "").strip().lower()
            reranked.sort(
                key=lambda hit: (
                    1 if (qu.requested_page is not None and int(hit.metadata.get("page_num") or 0) == qu.requested_page) else 0,
                    1 if (req_sec and (
                        str(hit.metadata.get("section_title") or "").lower().startswith(f"{req_sec} ")
                        or f"section: {req_sec} " in hit.text[:260].lower()
                    )) else 0,
                    1 if (hit.metadata.get("has_table") or "[TABLE |" in hit.text) else 0,
                ),
                reverse=True,
            )
        rel_hits, _rej, rel_rep = validate_retrieval_relevance(
            reranked,
            qu,
            min_relevance_score=settings.RELEVANCE_THRESHOLD,
        )
        return res.results, rel_hits, rel_rep

    if settings.USE_HYBRID_SEARCH:
        for scope_name, tier_filter, scope_desc in filter_cascade:
            raw_hits, rel_hits, rel_rep = _search_tier(search_query, tier_filter)
            # Retry reformulated queries within the same preferred scope before falling back
            if raw_hits and rel_rep and not rel_rep.has_relevant_evidence:
                for retry_q in qu.reformulated_queries[: settings.MAX_RETRIEVAL_RETRIES]:
                    r_raw, r_rel, r_rep = _search_tier(retry_q, tier_filter)
                    if r_rep and r_rep.has_relevant_evidence:
                        raw_hits, rel_hits, rel_rep = r_raw, r_rel, r_rep
                        search_query = retry_q
                        break

            cascade_log.append(
                {
                    "scope": scope_name,
                    "filter": tier_filter or {},
                    "candidates_after_filter": len(raw_hits),
                    "relevant_count": len(rel_hits),
                    "max_relevance": round(rel_rep.max_relevance_score, 3) if rel_rep else 0.0,
                }
            )
            if raw_hits:
                had_raw_candidates = True
                if not best_non_relevant_hits or (
                    rel_rep
                    and best_non_relevant_report
                    and rel_rep.max_relevance_score > best_non_relevant_report.max_relevance_score
                ):
                    best_non_relevant_hits = raw_hits
                    best_non_relevant_report = rel_rep
                    best_non_relevant_scope = (scope_name, scope_desc)

            if rel_rep and rel_rep.has_relevant_evidence:
                chosen_scope = scope_name
                chosen_scope_desc = scope_desc
                chosen_raw_hits = raw_hits
                chosen_relevant_hits = rel_hits
                chosen_relevance_report = rel_rep
                break

    stage_latencies["retrieval_ms"] = round((time.perf_counter() - t_ret0) * 1000.0, 2)

    # Build Citation objects if we found relevant evidence
    citations: List[Citation] = []
    if chosen_relevant_hits:
        max_emit = max(request.top_k, 8) if (qu.requests_table or qu.decomposed_subqueries) else request.top_k
        rel_by_id = (
            {a.chunk_id: a.relevance_score for a in chosen_relevance_report.assessments}
            if chosen_relevance_report
            else {}
        )
        for hit in chosen_relevant_hits[:max_emit]:
            rel_val = rel_by_id.get(hit.chunk_id)
            cal_sim = calibrate_hybrid_similarity(
                dense_score=hit.dense_score,
                bm25_score=hit.bm25_score,
                query=search_query,
                excerpt=hit.text,
                metadata_text=" ".join(
                    str(hit.metadata.get(k) or "")
                    for k in ("content_manufacturer", "manufacturer", "asset_type", "manual_id", "section_title")
                ),
                topic_synonyms=qu.synonym_expansions,
            )
            # On very small corpora (e.g. single 3-page manual), BM25 IDF collapses toward 0 even on exact matches.
            # When topic/intent relevance is verified high (>= 0.75), avoid falsely dropping verified evidence.
            if rel_val is not None and rel_val >= 0.75:
                cal_sim = max(cal_sim, round(min(0.95, rel_val * 0.92), 4))
            citations.append(
                Citation(
                    document_name=str(hit.metadata.get("document_name") or hit.metadata.get("filename") or "Unknown"),
                    manual_id=str(hit.metadata.get("manual_id") or "UNKNOWN"),
                    manufacturer=str(
                        hit.metadata.get("content_manufacturer")
                        or hit.metadata.get("manufacturer")
                        or "Unknown"
                    ),
                    asset_type=str(hit.metadata.get("asset_type") or "electrical_equipment"),
                    page_num=int(hit.metadata.get("page_num") or 1),
                    printed_page=(
                        int(hit.metadata["printed_page"])
                        if hit.metadata.get("printed_page") is not None
                        else None
                    ),
                    section_title=(
                        str(hit.metadata["section_title"])
                        if hit.metadata.get("section_title")
                        else None
                    ),
                    content_manufacturer=(
                        str(hit.metadata["content_manufacturer"])
                        if hit.metadata.get("content_manufacturer")
                        else None
                    ),
                    has_table=bool(hit.metadata.get("has_table") or "[TABLE |" in hit.text),
                    similarity_score=cal_sim,
                    relevance_score=rel_val,
                    verified=True,
                    excerpt=hit.text,
                    images=[],
                )
            )

    # Build nearest sections preview for NOT_IN_MANUAL self-explaining guidance
    closest_sections: List[Dict[str, Any]] = []
    if not citations and best_non_relevant_hits:
        seen_sec: set[tuple[str, int]] = set()
        for h in best_non_relevant_hits[:5]:
            mid = str(h.metadata.get("manual_id") or "UNKNOWN")
            pg = int(h.metadata.get("page_num") or 1)
            if (mid, pg) in seen_sec:
                continue
            seen_sec.add((mid, pg))
            closest_sections.append(
                {
                    "manual_id": mid,
                    "manufacturer": str(h.metadata.get("content_manufacturer") or h.metadata.get("manufacturer") or "Unknown"),
                    "page_num": pg,
                    "printed_page": h.metadata.get("printed_page"),
                    "section_title": h.metadata.get("section_title") or h.text[:80].replace("\n", " "),
                    "score": round(float(h.dense_score or 0.0), 3),
                }
            )

    # Check if NO manual exists for the requested scope when no relevant evidence was found
    requested_has_matching_manual = True
    if norm_manual_id:
        requested_has_matching_manual = any(
            m["manual_id"] == norm_manual_id and m.get("status") == "indexed" and int(m.get("embedded_chunk_count") or 0) > 0
            for m in manuals_list
        )
    elif norm_manufacturer or norm_asset_type:
        requested_has_matching_manual = any(
            m.get("status") == "indexed"
            and int(m.get("embedded_chunk_count") or 0) > 0
            and (not norm_asset_type or normalize_asset_category(m.get("asset_category")) == norm_asset_type)
            and (
                not norm_manufacturer
                or normalize_manufacturer(m.get("manufacturer")) == norm_manufacturer
                or normalize_manufacturer(m.get("content_manufacturer")) == norm_manufacturer
            )
            for m in manuals_list
        )

    t_gen0 = time.perf_counter()
    if citations:
        elapsed_retrieval = time.perf_counter() - t_req0
        llm_budget = 18.0 if (qu.requests_table or qu.decomposed_subqueries) else max(1.8, min(2.9, 3.65 - elapsed_retrieval))
        response = generate_grounded_answer(
            query=request.query,
            citations=citations,
            similarity_threshold=settings.SIMILARITY_THRESHOLD,
            search_query=search_query,
            output_language=output_language,
            provenance_tracker=tracker,
            query_understanding=qu,
            relevance_report=chosen_relevance_report,
            had_raw_candidates=had_raw_candidates,
            llm_budget_seconds=llm_budget,
        )
        if response.is_grounded and response.citations:
            response.outcome_category = OutcomeCategory.ANSWERED.value
            fallback_note = ""
            if filter_dict and chosen_scope != filter_cascade[0][0]:
                fallback_note = f" (fallback from requested {filter_cascade[0][2]})"
            response.scope_used = chosen_scope
            response.scope_explanation = f"Searched {chosen_scope_desc}{fallback_note}."
        else:
            response.outcome_category = OutcomeCategory.NOT_IN_MANUAL.value
            best_score = round(chosen_relevance_report.max_relevance_score, 2) if chosen_relevance_report else 0.0
            response.scope_used = chosen_scope
            response.scope_explanation = f"Searched {chosen_scope_desc} ({len(chosen_raw_hits)} chunks examined, best match score {best_score})."
            response.answer = (
                f"Searched {chosen_scope_desc} ({len(chosen_raw_hits)} chunks examined, best match score {best_score:.2f}), "
                "and the indexed manual(s) do not contain verified details covering this topic."
            )
            response.status_reason = response.scope_explanation
            response.closest_sections = closest_sections
    else:
        # Distinct, self-explaining non-answer outcomes (NEVER one generic refusal!)
        if not requested_has_matching_manual:
            scope_label = (
                f"manual '{norm_manual_id}'"
                if norm_manual_id
                else " / ".join(p for p in (norm_manufacturer, norm_asset_type) if p) or "this asset"
            )
            msg = (
                f"No manual is indexed for {scope_label}. "
                "Upload a PDF manual in the OEM Knowledge Base or link this asset to an existing manual."
            )
            response = QueryResponse(
                query=request.query,
                answer=msg,
                citations=[],
                images=[],
                is_grounded=False,
                outcome_category=OutcomeCategory.NO_MANUAL_AVAILABLE.value,
                verification_status=VerificationStatus.RETRIEVAL_FAILED.value,
                status_reason=msg,
                scope_used=best_non_relevant_scope[0],
                scope_explanation=f"No manual indexed for {scope_label}; fallback across {best_non_relevant_scope[1]} found no relevant match.",
                closest_sections=closest_sections,
                max_similarity=0.0,
            )
        else:
            examined = len(best_non_relevant_hits)
            best_score = (
                round(best_non_relevant_report.max_relevance_score, 2)
                if best_non_relevant_report
                else 0.0
            )
            sec_hint = ""
            if closest_sections:
                sec_list = ", ".join(
                    f"p.{s['page_num']} ({s['section_title'][:45]})" for s in closest_sections[:3]
                )
                sec_hint = f" Closest sections found: {sec_list}."
            msg = (
                f"Searched {best_non_relevant_scope[1]} ({examined} chunks examined, best match score {best_score:.2f}) "
                f"and the manual does not cover this topic.{sec_hint}"
            )
            response = QueryResponse(
                query=request.query,
                answer=msg,
                citations=[],
                images=[],
                is_grounded=False,
                outcome_category=OutcomeCategory.NOT_IN_MANUAL.value,
                verification_status=VerificationStatus.INSUFFICIENT_EVIDENCE.value,
                status_reason=msg,
                scope_used=best_non_relevant_scope[0],
                scope_explanation=f"Searched {best_non_relevant_scope[1]} ({examined} chunks examined, best match score {best_score:.2f}).",
                closest_sections=closest_sections,
                max_similarity=best_score,
            )

    stage_latencies["generation_ms"] = round((time.perf_counter() - t_gen0) * 1000.0, 2)
    stage_latencies["total_ms"] = round((time.perf_counter() - t_req0) * 1000.0, 2)

    # Prepend telemetry physics sanity warning clearly if live telemetry looks inconsistent
    response.telemetry_warnings = telemetry_warnings
    if telemetry_warnings:
        warning_block = "\n".join(f"⚠️ {w}" for w in telemetry_warnings)
        response.answer = f"{warning_block}\n\n{response.answer}"

    # Attach complete per-turn debug trace for Admin Debug UI & structured logs
    active_hits = chosen_raw_hits or best_non_relevant_hits
    top_k_debug = [
        {
            "chunk_id": h.chunk_id,
            "manual_id": h.metadata.get("manual_id"),
            "manufacturer": h.metadata.get("content_manufacturer") or h.metadata.get("manufacturer"),
            "asset_type": h.metadata.get("asset_type"),
            "page_num": h.metadata.get("page_num"),
            "printed_page": h.metadata.get("printed_page"),
            "section_title": h.metadata.get("section_title"),
            "rrf_score": round(float(h.rrf_score), 5),
            "dense_score": round(float(h.dense_score), 4) if h.dense_score is not None else None,
            "bm25_score": round(float(h.bm25_score), 4) if h.bm25_score is not None else None,
            "excerpt_preview": h.text[:160].replace("\n", " "),
        }
        for h in active_hits[:8]
    ]
    response.debug_trace = {
        "original_query": request.query,
        "rewritten_query": search_query,
        "intent": qu.intent.value,
        "requested_filter": filter_dict,
        "filter_scope_used": response.scope_used,
        "filter_cascade": cascade_log,
        "candidates_before_filter": total_store_chunks,
        "candidates_after_filter": len(active_hits),
        "relevant_chunks_used": len(citations),
        "top_k_chunks": top_k_debug,
        "outcome_category": response.outcome_category,
        "telemetry_warnings": telemetry_warnings,
        "stage_latencies_ms": stage_latencies,
    }

    logger.info(
        "RAG_TURN outcome=%s scope=%s before=%d after=%d relevant=%d total_ms=%.1f query=%r rewritten=%r",
        response.outcome_category,
        response.scope_used,
        total_store_chunks,
        len(active_hits),
        len(citations),
        stage_latencies["total_ms"],
        request.query[:120],
        search_query[:120],
    )

    # Cache verified manual answers with verbatim citations & page references
    if (
        cache_eligible
        and response.outcome_category == OutcomeCategory.ANSWERED.value
        and response.verification_status == "Verified Manual Answer"
        and response.citations
    ):
        llm_router.store_cache(
            request.query,
            response.model_dump(mode="json"),
            manual_id=norm_manual_id,
            manufacturer=norm_manufacturer,
            asset_type=norm_asset_type,
            language=request.language,
        )

    return response


@app.get(
    "/rag/observability",
    summary="RAG Semantic Cache & Multi-Provider LLM Observability Dashboard",
    tags=["RAG Query"],
)
@app.get(
    "/api/v1/rag/observability",
    summary="RAG Semantic Cache & Multi-Provider LLM Observability Dashboard (v1)",
    tags=["RAG Query"],
)
def rag_observability_dashboard():
    """Return provider latency, token usage, circuit breaker states, fallback events, and cache hit rate."""
    return get_llm_router().get_observability_dashboard()


@app.delete(
    "/rag/cache",
    summary="Invalidate Semantic Query Cache",
    tags=["RAG Query"],
)
@app.delete(
    "/api/v1/rag/cache",
    summary="Invalidate Semantic Query Cache (v1)",
    tags=["RAG Query"],
)
def clear_rag_semantic_cache():
    """Clear all cached RAG semantic query responses."""
    removed = get_llm_router().invalidate_cache()
    return {"status": "cleared", "entries_removed": removed}


@app.get(
    "/provenance/summary",
    summary="OEM Document Page Index & Provenance Audit Summary",
    tags=["RAG Query"],
)
def provenance_summary():
    """Return registered OEM manuals, valid page counts, and query verification summary."""
    tracker = get_provenance_tracker()
    return {
        "audit": tracker.get_audit_summary(),
        "manuals": [
            {
                "manual_id": m.manual_id,
                "filename": m.filename,
                "manufacturer": m.manufacturer,
                "total_pages": m.total_pages,
                "indexed_pages": len(m.valid_pages),
            }
            for m in tracker.list_manuals()
        ],
    }


@app.delete(
    "/manual/{manual_id}",
    summary="Remove an Ingested Manual",
    tags=["Ingestion"],
)
def delete_manual_endpoint(manual_id: str):
    """
    Delete all vector records associated with a manual ID and remove the archived file.
    """
    clean_mid = manual_id.strip()
    if not clean_mid or "/" in clean_mid or "\\" in clean_mid or ".." in clean_mid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid manual_id.",
        )

    vstore = get_vector_store()
    reg = get_ingestion_registry(vstore)
    existing_rec = reg.get_manual(clean_mid)

    target_filenames: set[str] = set()
    if existing_rec and existing_rec.get("document_name"):
        doc_lower = str(existing_rec["document_name"]).strip().lower()
        if doc_lower:
            target_filenames.add(doc_lower)
            target_filenames.add(f"{clean_mid.lower()}_{doc_lower}")

    vstore.delete_manual(clean_mid)
    reg.delete_manual(clean_mid)
    _sync_rag_runtime(vstore, force=True)
    get_llm_router().invalidate_cache()

    # Clean up physical catalog PDF file (root or subfolders) and metadata entry from manuals directory
    deleted_files: List[str] = []
    if os.path.exists(settings.MANUALS_DIR):
        catalog_path = os.path.join(settings.MANUALS_DIR, "oem_catalog.json")
        if os.path.isfile(catalog_path):
            try:
                with open(catalog_path, "r", encoding="utf-8") as cf:
                    loaded = json.load(cf)
                if isinstance(loaded, dict) and isinstance(loaded.get("oems"), list):
                    kept = []
                    for item in loaded["oems"]:
                        if str(item.get("manual_id") or "").upper() == clean_mid.upper():
                            for k in ("file_name", "document_name"):
                                if item.get(k):
                                    target_filenames.add(str(item[k]).lower())
                        else:
                            kept.append(item)
                    loaded["oems"] = kept
                    with open(catalog_path, "w", encoding="utf-8") as cf:
                        json.dump(loaded, cf, indent=2, ensure_ascii=False)
            except Exception:
                pass

        mid_lower = clean_mid.lower()
        mid_underscored = mid_lower.replace("-", "_")
        for root, _dirs, files in os.walk(settings.MANUALS_DIR):
            for f_name in files:
                fl = f_name.lower()
                if not fl.endswith(".pdf"):
                    continue
                if (
                    fl.startswith(f"{mid_lower}_")
                    or fl == f"{mid_lower}.pdf"
                    or fl.startswith(f"{mid_underscored}_")
                    or fl == f"{mid_underscored}.pdf"
                    or fl in target_filenames
                ):
                    try:
                        os.remove(os.path.join(root, f_name))
                        deleted_files.append(f_name)
                    except OSError:
                        pass

    # Clean up extracted diagrams and images for this manual
    manual_img_dir = os.path.join(settings.IMAGES_DIR, clean_mid)
    if os.path.exists(manual_img_dir):
        shutil.rmtree(manual_img_dir, ignore_errors=True)

    return {
        "status": "success",
        "manual_id": clean_mid,
        "deleted_files": deleted_files,
        "message": f"All vectors and archived files for manual '{clean_mid}' have been removed.",
    }
