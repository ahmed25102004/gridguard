import io
import os
import shutil
from contextlib import asynccontextmanager
from typing import Optional
import pymupdf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import settings
from .embeddings.embedder import chunk_text_by_page, get_embedder
from .extraction import extract_page_content_and_media
from .prompts.qa_prompt import generate_grounded_answer
from .schemas.document import (
    IngestResponse,
    QueryRequest,
    QueryResponse,
)
from .vector_store import VectorStoreManager, get_vector_store
from .routes.analytics import analytics_router, AnalyticsEngineManager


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
    # Warm up vector store instance
    try:
        get_vector_store()
    except Exception:
        pass
    # Warm up tabular ML analytics engines for sub-50ms responses
    AnalyticsEngineManager.warm_up()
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
        chunks = chunk_text_by_page(
            text=page_text,
            page_num=page_num,
            manual_id=manual_id.strip(),
            asset_type=asset_type.strip(),
            manufacturer=manufacturer.strip(),
            document_name=filename,
            chunk_size=settings.CHUNK_SIZE,
            chunk_overlap=settings.CHUNK_OVERLAP,
            images=page_images,
            tables=page_tables,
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

    # 4. Save the catalog / manual PDF file to data/manuals/
    os.makedirs(settings.MANUALS_DIR, exist_ok=True)
    safe_filename = f"{manual_id.strip()}_{os.path.basename(filename)}"
    saved_file_path = os.path.join(settings.MANUALS_DIR, safe_filename)
    try:
        with open(saved_file_path, "wb") as f_out:
            f_out.write(content)
    except Exception:
        # If disk write fails, continue with vector ingestion
        saved_file_path = None

    # 5. Store in ChromaDB persistent vector collection
    vstore = get_vector_store()
    chunks_stored = vstore.add_chunks(all_chunks)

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


@app.post(
    "/query",
    response_model=QueryResponse,
    summary="Query Grounded Substation Knowledge Base",
    tags=["RAG Query"],
)
def query_knowledge_base(request: QueryRequest):
    """
    Query the ingested equipment manuals using cosine distance similarity search.
    Enforces strict grounding and returns citations with exact document names and page numbers.
    """
    vstore = get_vector_store()

    # Build metadata filter if specified
    filter_dict = {}
    if request.manual_id:
        filter_dict["manual_id"] = request.manual_id
    if request.manufacturer:
        filter_dict["manufacturer"] = request.manufacturer
    if request.asset_type:
        filter_dict["asset_type"] = request.asset_type

    citations = vstore.similarity_search(
        query=request.query,
        top_k=request.top_k,
        filter_dict=filter_dict if filter_dict else None,
    )

    return generate_grounded_answer(
        query=request.query,
        citations=citations,
        similarity_threshold=settings.SIMILARITY_THRESHOLD,
    )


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

    # Clean up physical catalog PDF file from manuals directory
    if os.path.exists(settings.MANUALS_DIR):
        for f_name in os.listdir(settings.MANUALS_DIR):
            if f_name.startswith(f"{manual_id.strip()}_"):
                try:
                    os.remove(os.path.join(settings.MANUALS_DIR, f_name))
                except OSError:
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
