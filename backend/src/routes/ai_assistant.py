from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.user import User
from ..schemas.ai_assistant import (
    AssistantQueryRequest,
    AssistantQueryResponse,
    ChatSessionCreateRequest,
    ChatSessionDetailResponse,
    ChatSessionSummaryResponse,
    ChatSessionUpdateRequest,
    ManualCatalogEntry,
    ManualIngestResponse,
    QALogResponse,
)
from ..services.ai_proxy_service import AIProxyService
from ..services.audit_service import extract_client_ip, record_audit_event


router = APIRouter(
    prefix="/api/v1/ai/assistant",
    tags=["AI Maintenance Assistant"],
)

ALLOWED_ASSISTANT_ROLES = {"Admin", "Engineer", "Technician"}


def require_assistant_access(
    current_user: User = Depends(get_current_user),
) -> User:
    """
    Enforce role-based permission checks ensuring only authorized technicians,
    engineers, and admins can query AI equipment manuals.
    """
    user_role = getattr(current_user.role, "name", None)
    if not current_user.is_active or user_role not in ALLOWED_ASSISTANT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Access forbidden: AI Maintenance Assistant requires Technician, "
                f"Engineer, or Admin role. Current role: '{user_role}'."
            ),
        )
    return current_user


def get_ai_proxy_service() -> AIProxyService:
    """Dependency provider enabling clean HTTP client mocking in unit/integration tests."""
    return AIProxyService()


@router.post(
    "/query",
    response_model=AssistantQueryResponse,
    status_code=status.HTTP_200_OK,
    summary="Query AI Equipment Manual Assistant",
    description=(
        "Sanitizes technician/engineer troubleshooting queries, forwards them to the "
        "AI RAG microservice under a strict 4.0-second timeout, and persists a QALog audit record."
    ),
)
async def query_ai_assistant(
    payload: AssistantQueryRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
) -> AssistantQueryResponse:
    return await proxy_service.query_assistant(
        db=db,
        current_user=current_user,
        request=payload,
    )


@router.get(
    "/sessions",
    response_model=List[ChatSessionSummaryResponse],
    summary="List Current User Chat Sessions",
    description="Returns all saved AI Copilot conversation threads owned strictly by the authenticated user.",
)
def list_chat_sessions(
    asset_id: Optional[int] = Query(default=None, ge=1, description="Filter chats by asset ID"),
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
) -> List[ChatSessionSummaryResponse]:
    return AIProxyService.list_sessions(
        db=db,
        current_user=current_user,
        asset_id=asset_id,
        limit=limit,
    )


@router.post(
    "/sessions",
    response_model=ChatSessionSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create New Chat Session",
    description="Creates a new persistent AI Copilot chat session owned by the authenticated user.",
)
def create_chat_session(
    payload: Optional[ChatSessionCreateRequest] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
) -> ChatSessionSummaryResponse:
    return AIProxyService.create_session(
        db=db,
        current_user=current_user,
        request=payload or ChatSessionCreateRequest(),
    )


@router.get(
    "/sessions/{session_id}",
    response_model=ChatSessionDetailResponse,
    summary="Get Saved Chat Session Messages",
    description="Retrieves a single owned chat session with its chronological Q&A history and citations.",
)
def get_chat_session_detail(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
) -> ChatSessionDetailResponse:
    return AIProxyService.get_session_detail(
        db=db,
        current_user=current_user,
        session_id=session_id,
    )


@router.patch(
    "/sessions/{session_id}",
    response_model=ChatSessionSummaryResponse,
    summary="Rename Chat Session",
    description="Updates the display title of a saved chat session owned by the authenticated user.",
)
def rename_chat_session(
    session_id: int,
    payload: ChatSessionUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
) -> ChatSessionSummaryResponse:
    return AIProxyService.rename_session(
        db=db,
        current_user=current_user,
        session_id=session_id,
        title=payload.title,
    )


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete Chat Session",
    description="Permanently deletes an owned chat session and its saved messages.",
)
def delete_chat_session(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
) -> Response:
    AIProxyService.delete_session(
        db=db,
        current_user=current_user,
        session_id=session_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/history",
    response_model=List[QALogResponse],
    summary="Retrieve AI Assistant Q&A Audit Logs",
    description="Returns past assistant queries and cited answers scoped by user permissions.",
)
def get_qa_history(
    asset_id: Optional[int] = Query(default=None, ge=1, description="Filter history by asset ID"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
) -> List[QALogResponse]:
    return AIProxyService.list_history(
        db=db,
        current_user=current_user,
        asset_id=asset_id,
        limit=limit,
    )


@router.get(
    "/manuals",
    response_model=List[ManualCatalogEntry],
    summary="List Archived Equipment Manuals",
    description="Returns all archived OEM PDF manuals available in the Knowledge Base.",
)
def list_manuals(
    current_user: User = Depends(require_assistant_access),
) -> List[ManualCatalogEntry]:
    return AIProxyService.list_archived_manuals()


@router.post(
    "/manuals/ingest",
    response_model=ManualIngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and Index OEM PDF Manual (Admin/Engineer)",
)
async def upload_and_ingest_manual(
    request: Request,
    file: UploadFile = File(...),
    manual_id: str = Form(..., min_length=2, max_length=100),
    manufacturer: str = Form(..., min_length=2, max_length=100),
    asset_type: str = Form(..., min_length=2, max_length=100),
    version: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
) -> ManualIngestResponse:
    role_name = getattr(current_user.role, "name", None)
    if role_name not in {"Admin", "SuperAdmin", "Engineer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Uploading OEM manuals requires Engineer or Admin role.",
        )

    filename = file.filename or "manual.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF documents (.pdf) are supported.",
        )
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded PDF file is empty.",
        )

    result = await proxy_service.ingest_manual_pdf(
        filename=filename,
        content=content,
        manual_id=manual_id,
        asset_type=asset_type,
        manufacturer=manufacturer,
        version=version,
    )
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="MANUAL_INGEST",
        ip_address=extract_client_ip(request),
        after_values={
            "manual_id": result.manual_id,
            "document_name": result.document_name,
            "manufacturer": result.manufacturer,
            "chunks_ingested": result.chunks_ingested,
        },
        details=f"Indexed OEM manual {result.manual_id} ({result.chunks_ingested} chunks)",
    )
    return result


@router.post(
    "/manuals/ingest/async",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue OEM PDF Manual for Non-Blocking Background Ingestion (Admin/Engineer)",
)
async def upload_and_ingest_manual_async(
    request: Request,
    file: UploadFile = File(...),
    manual_id: str = Form(..., min_length=2, max_length=100),
    manufacturer: str = Form(..., min_length=2, max_length=100),
    asset_type: str = Form(..., min_length=2, max_length=100),
    version: Optional[str] = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
):
    role_name = getattr(current_user.role, "name", None)
    if role_name not in {"Admin", "SuperAdmin", "Engineer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Uploading OEM manuals requires Engineer or Admin role.",
        )

    filename = file.filename or "manual.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF documents (.pdf) are supported.",
        )
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded PDF file is empty.",
        )

    result = await proxy_service.ingest_manual_pdf_async(
        filename=filename,
        content=content,
        manual_id=manual_id,
        asset_type=asset_type,
        manufacturer=manufacturer,
        version=version,
    )
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="MANUAL_INGEST_QUEUED",
        ip_address=extract_client_ip(request),
        after_values={
            "job_id": result.get("job_id"),
            "manual_id": result.get("manual_id"),
            "document_name": result.get("document_name"),
        },
        details=f"Queued async ingestion for OEM manual {manual_id} (job {result.get('job_id')})",
    )
    return result


@router.get(
    "/manuals/jobs/{job_id}",
    summary="Poll Live OEM PDF Manual Ingestion Job Status",
)
async def get_manual_ingestion_job_status(
    job_id: str,
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
):
    return await proxy_service.get_ingestion_job_status(job_id)


@router.get(
    "/rag-health",
    summary="Operator RAG Health Dashboard (Manuals, Chunks, Linked/Unlinked Assets, Warnings)",
)
async def get_rag_health_dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
):
    role_name = getattr(current_user.role, "name", None)
    if role_name not in {"Admin", "SuperAdmin", "Engineer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: RAG Health diagnostics require Engineer or Admin role.",
        )
    return await proxy_service.get_rag_health(db)


@router.get(
    "/observability",
    summary="RAG Semantic Cache & Multi-Provider LLM Observability Dashboard",
    description="Returns live Redis semantic cache hit rate, provider latency, token consumption, circuit breaker states, and fallback events.",
)
async def get_rag_observability_metrics(
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
):
    return await proxy_service.get_rag_observability()


@router.delete(
    "/cache",
    summary="Clear RAG Semantic Query Cache (Admin/Engineer)",
    description="Invalidates cached semantic query embeddings and responses in the AI microservice.",
)
async def clear_rag_semantic_cache(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
):
    role_name = getattr(current_user.role, "name", None)
    if role_name not in {"Admin", "SuperAdmin", "Engineer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Clearing RAG semantic cache requires Engineer or Admin role.",
        )
    result = await proxy_service.clear_rag_cache()
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="RAG_CACHE_CLEARED",
        ip_address=extract_client_ip(request),
        after_values=result,
        details=f"Cleared RAG semantic cache ({result.get('entries_removed', 0)} entries removed)",
    )
    return result


@router.delete(
    "/manuals/{manual_id}",
    summary="Delete an Indexed OEM PDF Manual (Admin/Engineer)",
    description="Removes all vector chunks, BM25 index entries, registry state, archived PDF, and unlinks any assets bound to this manual_id.",
)
async def delete_oem_manual(
    manual_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
):
    role_name = getattr(current_user.role, "name", None)
    if role_name not in {"Admin", "SuperAdmin", "Engineer"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Deleting OEM manuals requires Engineer or Admin role.",
        )
    result = await proxy_service.delete_manual(manual_id, db)
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="MANUAL_DELETE",
        ip_address=extract_client_ip(request),
        after_values=result,
        details=f"Deleted OEM manual '{manual_id}' (unlinked {result.get('unlinked_assets', 0)} asset(s))",
    )
    return result


@router.post(
    "/summarize-asset/{asset_id}",
    summary="Generate 30-Day Executive Asset Inspection Brief (JSON / Markdown / PDF)",
    description="Fetches 30-day telemetry, alerts, outages, and technician work logs from PostgreSQL and synthesizes a grounded executive inspection brief via the AI Summarizer Agent.",
)
async def summarize_asset_inspection_brief(
    asset_id: int,
    request: Request,
    format: str = Query(default="json", pattern="^(json|markdown|pdf)$"),
    window_days: int = Query(default=30, ge=1, le=365),
    language: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_assistant_access),
    proxy_service: AIProxyService = Depends(get_ai_proxy_service),
):
    payload, content_type, asset_code = await proxy_service.summarize_asset(
        db=db,
        current_user=current_user,
        asset_id=asset_id,
        window_days=window_days,
        output_format=format,
        language=language,
    )
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="ASSET_INSPECTION_SUMMARY",
        asset_id=asset_id,
        ip_address=extract_client_ip(request),
        after_values={"asset_code": asset_code, "format": format, "window_days": window_days},
        details=f"Generated {format.upper()} inspection summary brief for {asset_code} ({window_days}d window)",
    )
    if format in {"pdf", "markdown"}:
        ext = "pdf" if format == "pdf" else "md"
        safe_code = "".join(c if c.isalnum() or c in "-_" else "_" for c in asset_code)
        return Response(
            content=payload,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="inspection_brief_{safe_code}.{ext}"',
                "X-Content-Type-Options": "nosniff",
            },
        )
    return payload


@router.get(
    "/manuals/{document_name}",
    summary="Fetch Cited Equipment Manual PDF",
    description="Serves an archived OEM manual PDF for the embedded CitationBadge viewer modal.",
)
def fetch_manual_pdf(
    document_name: str,
    current_user: User = Depends(require_assistant_access),
) -> Response:
    pdf_bytes, clean_name = AIProxyService.resolve_local_manual_pdf(document_name)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{clean_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
