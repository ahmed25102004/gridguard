import io
import json
import os
import shutil
import time
from contextlib import asynccontextmanager
from typing import Optional
import pymupdf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, status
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
from .rag.llm_router import get_llm_router
from .rag.provenance_tracker import ProvenanceTracker
from .rag.query_understanding import understand_query
from .rag.relevance_validator import validate_retrieval_relevance
from .schemas.document import (
    Citation,
    IngestResponse,
    QueryRequest,
    QueryResponse,
)
from .vector_store import VectorStoreManager, get_vector_store
from .routes.analytics import analytics_router, AnalyticsEngineManager
from .routes.predictive import predictive_router, PredictiveEngineManager
from .routes.inference import inference_router, InferenceEngineManager


_runtime_lock_state = {
    "store_key": None,
    "chunk_count": -1,
    "retriever": None,
    "tracker": ProvenanceTracker(verify_excerpt_in_page=True),
}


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
    """
    vstore = get_vector_store()
    return {
        "status": "healthy",
        "service": settings.SERVICE_NAME,
        "version": settings.SERVICE_VERSION,
        "chroma_collection": settings.CHROMA_COLLECTION_NAME,
        "total_chunks_indexed": vstore.count(),
    }


@app.post(
    "/ingest/manual",
    response_model=IngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest Substation Equipment PDF Manual",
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
    Ingest and index a PDF manual for substation equipment.
    Extracts text page by page using PyMuPDF, chunks text preserving exact page provenance,
    generates vector embeddings, and stores them in persistent ChromaDB.
    """
    # 1. Validate file extension
    filename = file.filename or "manual.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid file format: '{filename}'. Only PDF documents (.pdf) are supported.",
        )

    # 2. Read PDF binary content into memory
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded PDF file is empty (0 bytes).",
        )

    try:
        pdf_doc = pymupdf.open(stream=content, filetype="pdf")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to parse PDF document: {str(exc)}",
        )

    total_pages = len(pdf_doc)
    if total_pages == 0:
        pdf_doc.close()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded PDF document contains no readable pages.",
        )

    all_chunks = []
    total_extracted_images = 0
    total_extracted_tables = 0
    # Derive manufacturer strictly from document content (cover page), NEVER filename
    content_manufacturer = extract_document_manufacturer(pdf_doc)

    # 3. Extract text, structured tables, and technical diagrams page-by-page
    for page_idx in range(total_pages):
        page_text, page_images, page_tables = extract_page_content_and_media(
            doc=pdf_doc,
            page_idx=page_idx,
            manual_id=manual_id.strip(),
            images_base_dir=settings.IMAGES_DIR,
        )
        total_extracted_images += len(page_images)
        total_extracted_tables += len(page_tables)

        page_num = page_idx + 1
        page_meta = extract_page_metadata(page_text, page_num)
        chunks = chunk_text_by_page(
            text=page_text,
            page_num=page_num,
            manual_id=manual_id.strip(),
            asset_type=_normalize_filter_value("asset_type", asset_type),
            manufacturer=_normalize_filter_value("manufacturer", manufacturer),
            document_name=filename,
            chunk_size=settings.CHUNK_SIZE,
            chunk_overlap=settings.CHUNK_OVERLAP,
            images=page_images,
            tables=page_tables,
            printed_page=page_meta.get("printed_page"),
            section_title=page_meta.get("section_title"),
            content_manufacturer=content_manufacturer,
        )
        all_chunks.extend(chunks)

    pdf_doc.close()

    if not all_chunks:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "No readable textual content could be extracted from this PDF. "
                "Scanned image-only PDFs without OCR are not supported in baseline ingestion."
            ),
        )

    # 4. Store in ChromaDB FIRST so a failed embedding step never leaves an unindexed orphan PDF card
    vstore = get_vector_store()
    chunks_stored = vstore.add_chunks(all_chunks)
    _sync_rag_runtime(vstore, force=True)
    get_llm_router().invalidate_cache()

    # 5. Save the catalog / manual PDF file to data/manuals/ and upsert catalog metadata
    os.makedirs(settings.MANUALS_DIR, exist_ok=True)
    clean_manual_id = manual_id.strip()
    clean_asset_type = asset_type.strip()
    clean_manufacturer = content_manufacturer or manufacturer.strip()
    safe_filename = f"{clean_manual_id}_{os.path.basename(filename)}"
    saved_file_path = os.path.join(settings.MANUALS_DIR, safe_filename)
    try:
        with open(saved_file_path, "wb") as f_out:
            f_out.write(content)
        catalog_path = os.path.join(settings.MANUALS_DIR, "oem_catalog.json")
        catalog_data = {"oems": []}
        if os.path.isfile(catalog_path):
            try:
                with open(catalog_path, "r", encoding="utf-8") as cf:
                    loaded = json.load(cf)
                if isinstance(loaded, dict) and isinstance(loaded.get("oems"), list):
                    catalog_data = loaded
            except Exception:
                catalog_data = {"oems": []}

        entry = {
            "manual_id": clean_manual_id,
            "oem": clean_manufacturer,
            "equipment_type": clean_asset_type,
            "model_name": f"{clean_manufacturer} {clean_asset_type}",
            "voltage_class": version.strip() if version and version.strip() else None,
            "file_name": safe_filename,
            "document_name": os.path.basename(filename),
            "total_pages": total_pages,
        }
        existing_list = [
            item
            for item in catalog_data["oems"]
            if str(item.get("file_name") or "").lower() != safe_filename.lower()
            and str(item.get("manual_id") or "").upper() != clean_manual_id.upper()
        ]
        existing_list.append(entry)
        catalog_data["oems"] = existing_list
        with open(catalog_path, "w", encoding="utf-8") as cf:
            json.dump(catalog_data, cf, indent=2, ensure_ascii=False)
    except Exception:
        saved_file_path = None

    return IngestResponse(
        status="success",
        manual_id=manual_id.strip(),
        document_name=filename,
        asset_type=asset_type.strip(),
        manufacturer=manufacturer.strip(),
        total_pages=total_pages,
        chunks_ingested=chunks_stored,
        images_extracted=total_extracted_images,
        tables_extracted=total_extracted_tables,
        saved_file_path=saved_file_path,
        message=(
            f"Successfully ingested {chunks_stored} chunks across {total_pages} pages into ChromaDB "
            f"({total_extracted_tables} tables, {total_extracted_images} diagrams/images archived)."
        ),
    )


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
    """Align SQLite/UI asset metadata casing with lowercase OEM ChromaDB tags."""
    clean = value.strip()
    low = clean.lower()
    if field == "asset_type":
        if "transformer" in low:
            return "transformer"
        if any(k in low for k in ("switchgear", "gis", "rmu", "breaker", "switchboard")):
            return "switchgear"
        return low
    if field == "manufacturer":
        mfr_map = {
            "abb": "ABB",
            "siemens": "Siemens",
            "schneider": "Schneider Electric",
            "schneider electric": "Schneider Electric",
            "ge": "GE",
            "hitachi": "Hitachi",
        }
        return mfr_map.get(low, clean)
    return clean


@app.post(
    "/query",
    response_model=QueryResponse,
    summary="Query Grounded Substation Knowledge Base",
    tags=["RAG Query"],
)
def query_knowledge_base(request: QueryRequest):
    """
    Query the ingested equipment manuals via Intent Understanding, Hybrid Search (Vector + BM25 RRF),
    Intent-Aware Reranking, Retrieval Relevance Validation, Retry/Reformulation, and Grounded Synthesis.
    """
    t_req0 = time.perf_counter()
    vstore = get_vector_store()

    # Build metadata filter if specified, aligning casing with indexed OEM manual tags
    filter_dict = {}
    if request.manual_id:
        filter_dict["manual_id"] = request.manual_id.strip()
    if request.manufacturer:
        filter_dict["manufacturer"] = _normalize_filter_value("manufacturer", request.manufacturer)
    if request.asset_type:
        filter_dict["asset_type"] = _normalize_filter_value("asset_type", request.asset_type)

    # Semantic cache lookup (cosine similarity > 0.96) preserving verbatim verified citations
    llm_router = get_llm_router()
    cache_eligible = not (request.previous_query and request.previous_query.strip())
    if cache_eligible and vstore.count() > 0:
        cache_hit = llm_router.lookup_cache(
            request.query,
            manual_id=filter_dict.get("manual_id"),
            manufacturer=filter_dict.get("manufacturer"),
            asset_type=filter_dict.get("asset_type"),
            language=request.language,
        )
        if cache_hit is not None:
            return QueryResponse.model_validate(cache_hit.response)

    qu = understand_query(
        query=request.query,
        previous_query=request.previous_query,
        language=request.language,
        manufacturer=filter_dict.get("manufacturer"),
        asset_type=filter_dict.get("asset_type"),
    )
    search_query = qu.primary_search_query or request.query
    output_language = qu.language

    retriever, tracker = _sync_rag_runtime(vstore)
    relevance_report = None
    had_raw_candidates = False
    citations = []

    def _run_hybrid_once(active_q: str, active_filter: Optional[dict]):
        nonlocal had_raw_candidates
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
        if not res.results and "asset_type" in effective_filter:
            relaxed = {k: v for k, v in effective_filter.items() if k != "asset_type"}
            if qu.decomposed_subqueries:
                res = retriever.search_multi_query(
                    queries=[active_q, *qu.decomposed_subqueries],
                    top_k=effective_top_k,
                    filter_dict=relaxed if relaxed else None,
                    candidate_multiplier=4,
                )
            else:
                res = retriever.search(
                    query=active_q,
                    top_k=effective_top_k,
                    filter_dict=relaxed if relaxed else None,
                    candidate_multiplier=4,
                )
        if res.results:
            had_raw_candidates = True

        # Neighbor-chunk expansion: pull adjacent chunks & complete page tables on the same page
        candidates = (
            retriever.expand_neighbor_chunks(
                res.results,
                window=1,
                include_page_tables=True,
                max_total=12,
            )
            if is_table_or_multi
            else res.results
        )

        reranked = retriever.rerank_for_intent(
            candidates,
            qu,
            min_relevance_score=settings.RELEVANCE_THRESHOLD,
        )
        # Preserve atomic table chunks ahead of narrative duplicates when a table/page/section is requested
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
        return validate_retrieval_relevance(
            reranked,
            qu,
            min_relevance_score=settings.RELEVANCE_THRESHOLD,
        )

    if settings.USE_HYBRID_SEARCH and vstore.count() > 0:
        relevant_hits, _rejected, relevance_report = _run_hybrid_once(search_query, filter_dict)

        # Retry with query reformulations when initial retrieval lacked topic relevance
        if not relevance_report.has_relevant_evidence:
            for retry_q in qu.reformulated_queries[: settings.MAX_RETRIEVAL_RETRIES]:
                r_hits, _r_rej, r_report = _run_hybrid_once(retry_q, filter_dict)
                if r_report.has_relevant_evidence:
                    relevant_hits = r_hits
                    relevance_report = r_report
                    search_query = retry_q
                    break

        max_emit = max(request.top_k, 8) if (qu.requests_table or qu.decomposed_subqueries) else request.top_k
        citations = [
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
                similarity_score=calibrate_hybrid_similarity(
                    dense_score=hit.dense_score,
                    bm25_score=hit.bm25_score,
                    query=search_query,
                    excerpt=hit.text,
                    metadata_text=" ".join(
                        str(hit.metadata.get(k) or "")
                        for k in ("content_manufacturer", "manufacturer", "document_name", "asset_type", "manual_id", "section_title")
                    ),
                    topic_synonyms=qu.synonym_expansions,
                ),
                relevance_score=next(
                    (
                        a.relevance_score
                        for a in relevance_report.assessments
                        if a.chunk_id == hit.chunk_id
                    ),
                    None,
                )
                if relevance_report
                else None,
                verified=True,
                excerpt=hit.text,
                images=[],
            )
            for hit in relevant_hits[:max_emit]
        ]
    else:
        raw_citations = vstore.similarity_search(
            query=search_query,
            top_k=max(request.top_k, 8),
            filter_dict=filter_dict if filter_dict else None,
        )
        if not raw_citations and "asset_type" in filter_dict and (
            "manufacturer" in filter_dict or "manual_id" in filter_dict
        ):
            relaxed_filter = {k: v for k, v in filter_dict.items() if k != "asset_type"}
            raw_citations = vstore.similarity_search(
                query=search_query,
                top_k=max(request.top_k, 8),
                filter_dict=relaxed_filter if relaxed_filter else None,
            )
        had_raw_candidates = len(raw_citations) > 0
        rel_hits, _rej, relevance_report = validate_retrieval_relevance(
            raw_citations,
            qu,
            min_relevance_score=settings.RELEVANCE_THRESHOLD,
        )
        citations = rel_hits[: request.top_k]

    elapsed_retrieval = time.perf_counter() - t_req0
    if qu.requests_table or qu.decomposed_subqueries:
        llm_budget = 18.0
    else:
        llm_budget = max(1.8, min(2.9, 3.65 - elapsed_retrieval))

    response = generate_grounded_answer(
        query=request.query,
        citations=citations,
        similarity_threshold=settings.SIMILARITY_THRESHOLD,
        search_query=search_query,
        output_language=output_language,
        provenance_tracker=tracker,
        query_understanding=qu,
        relevance_report=relevance_report,
        had_raw_candidates=had_raw_candidates,
        llm_budget_seconds=llm_budget,
    )

    # Cache verified manual answers with verbatim citations & page references
    if (
        cache_eligible
        and response.verification_status == "Verified Manual Answer"
        and response.citations
    ):
        llm_router.store_cache(
            request.query,
            response.model_dump(mode="json"),
            manual_id=filter_dict.get("manual_id"),
            manufacturer=filter_dict.get("manufacturer"),
            asset_type=filter_dict.get("asset_type"),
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
    vstore = get_vector_store()
    vstore.delete_manual(manual_id)
    _sync_rag_runtime(vstore, force=True)
    get_llm_router().invalidate_cache()

    # Clean up physical catalog PDF file and metadata entry from manuals directory
    if os.path.exists(settings.MANUALS_DIR):
        for f_name in os.listdir(settings.MANUALS_DIR):
            if f_name.startswith(f"{manual_id.strip()}_"):
                try:
                    os.remove(os.path.join(settings.MANUALS_DIR, f_name))
                except OSError:
                    pass
        catalog_path = os.path.join(settings.MANUALS_DIR, "oem_catalog.json")
        if os.path.isfile(catalog_path):
            try:
                with open(catalog_path, "r", encoding="utf-8") as cf:
                    loaded = json.load(cf)
                if isinstance(loaded, dict) and isinstance(loaded.get("oems"), list):
                    loaded["oems"] = [
                        item
                        for item in loaded["oems"]
                        if str(item.get("manual_id") or "").upper() != manual_id.strip().upper()
                    ]
                    with open(catalog_path, "w", encoding="utf-8") as cf:
                        json.dump(loaded, cf, indent=2, ensure_ascii=False)
            except Exception:
                pass

    # Clean up extracted diagrams and images for this manual
    manual_img_dir = os.path.join(settings.IMAGES_DIR, manual_id.strip())
    if os.path.exists(manual_img_dir):
        shutil.rmtree(manual_img_dir, ignore_errors=True)

    return {
        "status": "success",
        "manual_id": manual_id,
        "message": f"All vectors and archived files for manual '{manual_id}' have been removed.",
    }
