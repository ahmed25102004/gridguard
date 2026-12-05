from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.user import User
from ..schemas.ai_assistant import (
    AssistantQueryRequest,
    AssistantQueryResponse,
    QALogResponse,
)
from ..services.ai_proxy_service import AIProxyService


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
