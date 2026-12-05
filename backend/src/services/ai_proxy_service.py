import asyncio
import json
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
import httpx
from sqlalchemy.orm import Session

from ..models.asset import Asset
from ..models.qa_log import QALog
from ..models.user import User
from ..schemas.ai_assistant import (
    AssistantQueryRequest,
    AssistantQueryResponse,
    CitationBadgeData,
    QALogResponse,
)


AI_SERVICE_BASE_URL = os.getenv("AI_SERVICE_URL", "http://127.0.0.1:8001").rstrip("/")
AI_PROXY_TIMEOUT_SECONDS = float(os.getenv("AI_PROXY_TIMEOUT_SECONDS", "4.0"))

# Strict maximum timeout bound (requirements mandate <= 4.0 seconds)
ENFORCED_TIMEOUT_SECONDS = min(4.0, max(0.1, AI_PROXY_TIMEOUT_SECONDS))

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
DEFAULT_LOCAL_MANUALS_DIR = Path(
    os.getenv("LOCAL_MANUALS_DIR", str(_REPO_ROOT / "ai-service" / "data" / "manuals"))
)


class AIProxyService:
    """
    Asynchronous HTTP proxy forwarding technician & engineer troubleshooting queries
    to the AI microservice with a strict 4.0-second timeout and QALog database auditing.
    """

    def __init__(
        self,
        ai_service_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ):
        self.ai_service_url = (ai_service_url or AI_SERVICE_BASE_URL).rstrip("/")
        raw_timeout = ENFORCED_TIMEOUT_SECONDS if timeout_seconds is None else float(timeout_seconds)
        self.timeout_seconds = min(4.0, max(0.05, raw_timeout))
        self._injected_client = http_client

    async def _post_to_ai_service(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Execute non-blocking POST /query against the AI microservice with strict 4.0s timeout."""
        target_url = f"{self.ai_service_url}/query"
        timeout_cfg = httpx.Timeout(self.timeout_seconds)

        try:
            if self._injected_client is not None:
                response = await asyncio.wait_for(
                    self._injected_client.post(
                        target_url,
                        json=payload,
                        timeout=timeout_cfg,
                    ),
                    timeout=self.timeout_seconds,
                )
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await asyncio.wait_for(
                        client.post(target_url, json=payload),
                        timeout=self.timeout_seconds,
                    )
        except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail=(
                    f"AI microservice request timed out after {self.timeout_seconds:.1f}s. "
                    "Please refine your query or try again."
                ),
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is currently unreachable.",
            ) from exc

        if response.status_code >= 500:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"AI microservice returned upstream error ({response.status_code}).",
            )
        if response.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"AI microservice rejected query ({response.status_code}).",
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI microservice returned malformed JSON.",
            ) from exc

        if not isinstance(data, dict) or "answer" not in data:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AI microservice response is missing required 'answer' field.",
            )

        return data

    @staticmethod
    def _normalize_citations(raw_citations: Any) -> List[CitationBadgeData]:
        """Validate and coerce upstream citations into CitationBadgeData schemas."""
        if not isinstance(raw_citations, list):
            return []

        normalized: List[CitationBadgeData] = []
        for item in raw_citations:
            if not isinstance(item, dict):
                continue
            doc_name = str(item.get("document_name") or item.get("filename") or "").strip()
            if not doc_name:
                continue
            try:
                page_num = max(1, int(item.get("page_num", 1)))
            except (TypeError, ValueError):
                page_num = 1
            try:
                sim = float(item.get("similarity_score", 0.0))
                sim = max(0.0, min(1.0, sim))
            except (TypeError, ValueError):
                sim = 0.0

            raw_images = item.get("images")
            images = [str(img) for img in raw_images] if isinstance(raw_images, list) else []

            normalized.append(
                CitationBadgeData(
                    document_name=doc_name,
                    manual_id=str(item.get("manual_id") or ""),
                    manufacturer=str(item.get("manufacturer") or "Unknown"),
                    asset_type=str(item.get("asset_type") or "Equipment"),
                    page_num=page_num,
                    similarity_score=round(sim, 4),
                    excerpt=str(item.get("excerpt") or ""),
                    images=images,
                )
            )
        return normalized

    async def query_assistant(
        self,
        db: Session,
        current_user: User,
        request: AssistantQueryRequest,
    ) -> AssistantQueryResponse:
        """
        Validate optional asset linkage, forward sanitized query to AI microservice,
        persist QALog audit record, and return grounded response with citations.
        """
        t0 = time.perf_counter()

        asset: Optional[Asset] = None
        if request.asset_id is not None:
            asset = db.query(Asset).filter(Asset.id == request.asset_id).first()
            if asset is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Asset with id={request.asset_id} not found.",
                )

        # Build upstream AI microservice payload (respecting user overrides or asset context)
        upstream_payload: Dict[str, Any] = {
            "query": request.query,
            "top_k": request.top_k,
        }
        if request.previous_query:
            upstream_payload["previous_query"] = request.previous_query
        if request.language:
            upstream_payload["language"] = request.language
        if request.manual_id:
            upstream_payload["manual_id"] = request.manual_id
        manufacturer = request.manufacturer or (asset.manufacturer if asset else None)
        asset_type = request.asset_type or (asset.asset_type if asset else None)
        if manufacturer:
            upstream_payload["manufacturer"] = manufacturer
        if asset_type:
            upstream_payload["asset_type"] = asset_type

        ai_data = await self._post_to_ai_service(upstream_payload)

        citations = self._normalize_citations(ai_data.get("citations"))
        answer_text = str(ai_data.get("answer") or "").strip()
        is_grounded = bool(ai_data.get("is_grounded", len(citations) > 0))
        try:
            max_similarity = float(ai_data.get("max_similarity", 0.0))
        except (TypeError, ValueError):
            max_similarity = 0.0

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        qa_log = QALog(
            user_id=current_user.id,
            asset_id=asset.id if asset else None,
            query=request.query,
            ai_response=answer_text,
            citations_json=json.dumps([c.model_dump() for c in citations]),
            is_grounded=is_grounded,
            max_similarity=max_similarity,
            latency_ms=latency_ms,
        )
        db.add(qa_log)
        db.commit()
        db.refresh(qa_log)

        return AssistantQueryResponse(
            log_id=qa_log.id,
            query=qa_log.query,
            answer=qa_log.ai_response,
            citations=citations,
            is_grounded=qa_log.is_grounded,
            max_similarity=qa_log.max_similarity,
            asset_id=qa_log.asset_id,
            latency_ms=latency_ms,
            timestamp=qa_log.timestamp,
        )

    @staticmethod
    def list_history(
        db: Session,
        current_user: User,
        asset_id: Optional[int] = None,
        limit: int = 50,
    ) -> List[QALogResponse]:
        """Return Q&A audit trail scoped by user role (Admins/Engineers see all, Technicians see own)."""
        query = db.query(QALog)
        user_role = getattr(current_user.role, "name", None)
        if user_role not in ("Admin", "Engineer"):
            query = query.filter(QALog.user_id == current_user.id)

        if asset_id is not None:
            query = query.filter(QALog.asset_id == asset_id)

        logs = query.order_by(QALog.timestamp.desc(), QALog.id.desc()).limit(limit).all()

        results: List[QALogResponse] = []
        for entry in logs:
            parsed = AIProxyService._normalize_citations(entry.parsed_citations())
            results.append(
                QALogResponse(
                    id=entry.id,
                    user_id=entry.user_id,
                    asset_id=entry.asset_id,
                    query=entry.query,
                    ai_response=entry.ai_response,
                    citations=parsed,
                    is_grounded=entry.is_grounded,
                    max_similarity=entry.max_similarity,
                    latency_ms=entry.latency_ms,
                    timestamp=entry.timestamp,
                )
            )
        return results

    @staticmethod
    def resolve_local_manual_pdf(document_name: str) -> Tuple[bytes, str]:
        """
        Safely locate and read an archived equipment manual PDF for the embedded
        frontend PDF viewer modal, strictly blocking directory traversal.
        """
        clean_name = Path(document_name).name.strip()
        if (
            not clean_name
            or clean_name != document_name.strip()
            or not clean_name.lower().endswith(".pdf")
            or ".." in document_name
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid PDF manual filename.",
            )

        base_dir = DEFAULT_LOCAL_MANUALS_DIR.resolve()
        if not base_dir.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Manual '{clean_name}' not found.",
            )

        for candidate in base_dir.rglob(clean_name):
            resolved = candidate.resolve()
            if resolved.is_file() and base_dir in resolved.parents:
                return resolved.read_bytes(), clean_name

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Manual '{clean_name}' is not available in the catalog.",
        )
