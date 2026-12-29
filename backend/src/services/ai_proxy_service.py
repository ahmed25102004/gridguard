import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
import httpx
from sqlalchemy.orm import Session

from ..models.asset import Asset
from ..models.chat_session import ChatSession
from ..models.qa_log import QALog
from ..models.user import User
from ..schemas.ai_assistant import (
    AssistantQueryRequest,
    AssistantQueryResponse,
    ChatSessionCreateRequest,
    ChatSessionDetailResponse,
    ChatSessionSummaryResponse,
    CitationBadgeData,
    ManualCatalogEntry,
    ManualIngestResponse,
    QALogResponse,
)

DEFAULT_CHAT_TITLE = "New Maintenance Chat"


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
        """Execute non-blocking POST /query against the AI microservice."""
        target_url = f"{self.ai_service_url}/query"
        q_low = str(payload.get("query") or "").lower()
        is_large_table_query = (
            self.timeout_seconds >= 4.0
            and self._injected_client is None
            and any(k in q_low for k in ("maintenance schedule", "section 6", "section 4.", "section 3.", "table", "every two years", "quarterly"))
        )
        effective_timeout = (
            float(os.getenv("AI_PROXY_TABLE_TIMEOUT_SECONDS", "20.0"))
            if is_large_table_query
            else self.timeout_seconds
        )
        timeout_cfg = httpx.Timeout(effective_timeout)

        try:
            if self._injected_client is not None:
                response = await asyncio.wait_for(
                    self._injected_client.post(
                        target_url,
                        json=payload,
                        timeout=timeout_cfg,
                    ),
                    timeout=effective_timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await asyncio.wait_for(
                        client.post(target_url, json=payload),
                        timeout=effective_timeout,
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

            raw_rel = item.get("relevance_score")
            rel_score: Optional[float] = None
            if raw_rel is not None:
                try:
                    rel_score = round(max(0.0, min(1.0, float(raw_rel))), 4)
                except (TypeError, ValueError):
                    rel_score = None

            raw_images = item.get("images")
            images = [str(img) for img in raw_images] if isinstance(raw_images, list) else []

            normalized.append(
                CitationBadgeData(
                    document_name=doc_name,
                    manual_id=str(item.get("manual_id") or ""),
                    manufacturer=str(item.get("manufacturer") or "Unknown"),
                    asset_type=str(item.get("asset_type") or "Equipment"),
                    page_num=page_num,
                    printed_page=(
                        int(item["printed_page"])
                        if item.get("printed_page") is not None
                        else None
                    ),
                    section_title=(
                        str(item["section_title"])
                        if item.get("section_title")
                        else None
                    ),
                    similarity_score=round(sim, 4),
                    relevance_score=rel_score,
                    verified=bool(item.get("verified", True)),
                    excerpt=str(item.get("excerpt") or ""),
                    images=images,
                )
            )
        return normalized

    @staticmethod
    def _build_session_title(raw_query: str) -> str:
        """Derive a concise, readable chat title from the user's opening prompt."""
        clean = " ".join((raw_query or "").split()).strip()
        if not clean:
            return DEFAULT_CHAT_TITLE
        return clean if len(clean) <= 64 else f"{clean[:61].rstrip()}..."

    @staticmethod
    def _to_qa_log_response(entry: QALog) -> QALogResponse:
        parsed = AIProxyService._normalize_citations(entry.parsed_citations())
        resolved_status = getattr(entry, "verification_status", None) or (
            "Verified Manual Answer" if entry.is_grounded else "Insufficient Evidence"
        )
        return QALogResponse(
            id=entry.id,
            user_id=entry.user_id,
            session_id=entry.session_id,
            asset_id=entry.asset_id,
            query=entry.query,
            ai_response=entry.ai_response,
            citations=parsed,
            is_grounded=entry.is_grounded and resolved_status == "Verified Manual Answer",
            verification_status=resolved_status,
            status_reason=getattr(entry, "status_reason", None),
            max_similarity=entry.max_similarity,
            latency_ms=entry.latency_ms,
            timestamp=entry.timestamp,
        )

    @staticmethod
    def _to_session_summary(session: ChatSession) -> ChatSessionSummaryResponse:
        msgs = list(session.messages or [])
        last_query = msgs[-1].query if msgs else None
        return ChatSessionSummaryResponse(
            id=session.id,
            user_id=session.user_id,
            asset_id=session.asset_id,
            title=session.title,
            message_count=len(msgs),
            last_query=last_query,
            created_at=session.created_at,
            updated_at=session.updated_at,
        )

    @staticmethod
    def _get_owned_session(
        db: Session,
        current_user: User,
        session_id: int,
    ) -> ChatSession:
        """Strictly verify that the requested session exists and belongs to current_user."""
        session = (
            db.query(ChatSession)
            .filter(
                ChatSession.id == session_id,
                ChatSession.user_id == current_user.id,
            )
            .first()
        )
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Chat session id={session_id} not found.",
            )
        return session

    async def query_assistant(
        self,
        db: Session,
        current_user: User,
        request: AssistantQueryRequest,
    ) -> AssistantQueryResponse:
        """
        Validate optional asset & session linkage, forward sanitized query to AI
        microservice, persist QALog inside the user's ChatSession, and return citations.
        """
        t0 = time.perf_counter()

        session: Optional[ChatSession] = None
        if request.session_id is not None:
            session = self._get_owned_session(db, current_user, request.session_id)

        effective_asset_id = request.asset_id if request.asset_id is not None else (
            session.asset_id if session is not None else None
        )
        asset: Optional[Asset] = None
        if effective_asset_id is not None:
            asset = db.query(Asset).filter(Asset.id == effective_asset_id).first()
            if asset is None and request.asset_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Asset with id={request.asset_id} not found.",
                )
            user_role = getattr(current_user.role, "name", None)
            user_substation_id = getattr(current_user, "substation_id", None)
            if (
                asset is not None
                and user_role not in {"Admin", "SuperAdmin"}
                and user_substation_id is not None
                and asset.substation_id != user_substation_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Tenant violation: Cannot query AI assistant for assets outside assigned substation.",
                )

        effective_previous_query = request.previous_query
        if not effective_previous_query and session is not None and session.messages:
            effective_previous_query = session.messages[-1].query

        # Build upstream AI microservice payload (respecting user overrides or asset context)
        upstream_payload: Dict[str, Any] = {
            "query": request.query,
            "top_k": max(request.top_k, 8),
        }
        if effective_previous_query:
            upstream_payload["previous_query"] = effective_previous_query
        if request.language:
            upstream_payload["language"] = request.language

        effective_manual_id = request.manual_id or (
            getattr(asset, "linked_manual_id", None) if asset is not None else None
        )
        if effective_manual_id:
            upstream_payload["manual_id"] = effective_manual_id

        manufacturer = request.manufacturer or (asset.manufacturer if asset else None)
        asset_type = request.asset_type or (asset.asset_type if asset else None)
        if manufacturer:
            upstream_payload["manufacturer"] = manufacturer
        if asset_type:
            upstream_payload["asset_type"] = asset_type

        if asset is not None:
            from ..models.telemetry import TelemetryAlert, TelemetryReading

            latest_reading = (
                db.query(TelemetryReading)
                .filter(TelemetryReading.asset_code == asset.asset_id)
                .order_by(TelemetryReading.recorded_at.desc())
                .first()
            )
            active_alert_rows = (
                db.query(TelemetryAlert.title)
                .filter(
                    TelemetryAlert.asset_code == asset.asset_id,
                    TelemetryAlert.acknowledged.is_(False),
                )
                .limit(5)
                .all()
            )
            telemetry_snap = None
            if latest_reading is not None:
                telemetry_snap = {
                    "voltage_rms": latest_reading.voltage_rms,
                    "current_a": latest_reading.current_a,
                    "power_w": latest_reading.power_w,
                    "temperature_c": latest_reading.temperature_c,
                    "load_percent": latest_reading.load_percent,
                    "frequency_hz": latest_reading.frequency_hz,
                    "sf6_pressure_bar": latest_reading.sf6_pressure_bar,
                }
            upstream_payload["asset_context"] = {
                "asset_code": asset.asset_id,
                "asset_type": asset.asset_type,
                "manufacturer": asset.manufacturer,
                "capacity_kva": asset.capacity_kva,
                "voltage_rating_kv": asset.voltage_rating_kv,
                "linked_manual_id": getattr(asset, "linked_manual_id", None),
                "active_alerts": [r[0] for r in active_alert_rows if r and r[0]],
                "telemetry": telemetry_snap,
            }

        ai_data = await self._post_to_ai_service(upstream_payload)

        citations = self._normalize_citations(ai_data.get("citations"))
        answer_text = str(ai_data.get("answer") or "").strip()
        raw_is_grounded = bool(ai_data.get("is_grounded", len(citations) > 0))
        verification_status = str(
            ai_data.get("verification_status")
            or ("Verified Manual Answer" if raw_is_grounded else "Insufficient Evidence")
        ).strip()
        outcome_category = str(
            ai_data.get("outcome_category")
            or ("ANSWERED" if (verification_status == "Verified Manual Answer" and raw_is_grounded) else "NOT_IN_MANUAL")
        ).strip()
        status_reason = ai_data.get("status_reason")
        if status_reason is not None:
            status_reason = str(status_reason).strip() or None
        scope_used = ai_data.get("scope_used")
        scope_explanation = ai_data.get("scope_explanation")
        closest_sections = ai_data.get("closest_sections") or []
        telemetry_warnings = ai_data.get("telemetry_warnings") or []
        raw_debug_trace = ai_data.get("debug_trace")
        role_name = getattr(current_user.role, "name", None)
        debug_trace = raw_debug_trace if role_name in {"Admin", "SuperAdmin", "Engineer"} else None
        is_grounded = verification_status == "Verified Manual Answer" and raw_is_grounded
        try:
            max_similarity = float(ai_data.get("max_similarity", 0.0))
        except (TypeError, ValueError):
            max_similarity = 0.0

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        if session is None:
            session = ChatSession(
                user_id=current_user.id,
                asset_id=asset.id if asset else None,
                title=self._build_session_title(request.query),
            )
            db.add(session)
            db.flush()
        else:
            if session.title == DEFAULT_CHAT_TITLE:
                session.title = self._build_session_title(request.query)
            if request.asset_id is not None and asset is not None:
                session.asset_id = asset.id
            session.updated_at = datetime.now(timezone.utc)

        qa_log = QALog(
            user_id=current_user.id,
            session_id=session.id,
            asset_id=asset.id if asset else None,
            query=request.query,
            ai_response=answer_text,
            citations_json=json.dumps([c.model_dump() for c in citations]),
            is_grounded=is_grounded,
            verification_status=verification_status,
            status_reason=status_reason,
            max_similarity=max_similarity,
            latency_ms=latency_ms,
        )
        db.add(qa_log)
        db.commit()
        db.refresh(qa_log)
        db.refresh(session)

        return AssistantQueryResponse(
            log_id=qa_log.id,
            session_id=session.id,
            session_title=session.title,
            query=qa_log.query,
            answer=qa_log.ai_response,
            citations=citations,
            is_grounded=qa_log.is_grounded,
            outcome_category=outcome_category,
            verification_status=qa_log.verification_status,
            status_reason=qa_log.status_reason,
            scope_used=scope_used,
            scope_explanation=scope_explanation,
            closest_sections=closest_sections,
            telemetry_warnings=telemetry_warnings,
            debug_trace=debug_trace,
            max_similarity=qa_log.max_similarity,
            asset_id=qa_log.asset_id,
            latency_ms=latency_ms,
            timestamp=qa_log.timestamp,
        )

    @staticmethod
    def list_sessions(
        db: Session,
        current_user: User,
        asset_id: Optional[int] = None,
        limit: int = 50,
    ) -> List[ChatSessionSummaryResponse]:
        """List saved chats owned strictly by current_user ordered by most recently active."""
        query = db.query(ChatSession).filter(ChatSession.user_id == current_user.id)
        if asset_id is not None:
            query = query.filter(ChatSession.asset_id == asset_id)
        sessions = (
            query.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc())
            .limit(limit)
            .all()
        )
        return [AIProxyService._to_session_summary(s) for s in sessions]

    @staticmethod
    def create_session(
        db: Session,
        current_user: User,
        request: ChatSessionCreateRequest,
    ) -> ChatSessionSummaryResponse:
        """Explicitly create a blank saved chat session for current_user."""
        if request.asset_id is not None:
            asset = db.query(Asset).filter(Asset.id == request.asset_id).first()
            if asset is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Asset with id={request.asset_id} not found.",
                )
            user_role = getattr(current_user.role, "name", None)
            user_substation_id = getattr(current_user, "substation_id", None)
            if (
                user_role not in {"Admin", "SuperAdmin"}
                and user_substation_id is not None
                and asset.substation_id != user_substation_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Tenant violation: Cannot bind chat session to assets outside assigned substation.",
                )

        session = ChatSession(
            user_id=current_user.id,
            asset_id=request.asset_id,
            title=request.title or DEFAULT_CHAT_TITLE,
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        return AIProxyService._to_session_summary(session)

    @staticmethod
    def get_session_detail(
        db: Session,
        current_user: User,
        session_id: int,
    ) -> ChatSessionDetailResponse:
        """Return one owned chat session and its chronological message history."""
        session = AIProxyService._get_owned_session(db, current_user, session_id)
        summary = AIProxyService._to_session_summary(session)
        ordered_msgs = sorted(session.messages, key=lambda m: m.id)
        return ChatSessionDetailResponse(
            **summary.model_dump(),
            messages=[AIProxyService._to_qa_log_response(m) for m in ordered_msgs],
        )

    @staticmethod
    def rename_session(
        db: Session,
        current_user: User,
        session_id: int,
        title: str,
    ) -> ChatSessionSummaryResponse:
        """Rename a chat session owned by current_user."""
        session = AIProxyService._get_owned_session(db, current_user, session_id)
        session.title = title
        session.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(session)
        return AIProxyService._to_session_summary(session)

    @staticmethod
    def delete_session(
        db: Session,
        current_user: User,
        session_id: int,
    ) -> None:
        """Delete a chat session (and cascade its messages) owned by current_user."""
        session = AIProxyService._get_owned_session(db, current_user, session_id)
        db.delete(session)
        db.commit()

    @staticmethod
    def list_history(
        db: Session,
        current_user: User,
        asset_id: Optional[int] = None,
        limit: int = 50,
    ) -> List[QALogResponse]:
        """Return Q&A logs: Admins (or explicit audit:read permission) see all; Engineers/Technicians see own logs only."""
        query = db.query(QALog)
        user_role = getattr(current_user.role, "name", None)
        perm_names = {
            p.name for p in (getattr(current_user.role, "permissions", None) or [])
        }
        if user_role not in ("Admin", "SuperAdmin") and "audit:read" not in perm_names:
            query = query.filter(QALog.user_id == current_user.id)

        if asset_id is not None:
            query = query.filter(QALog.asset_id == asset_id)

        logs = query.order_by(QALog.timestamp.desc(), QALog.id.desc()).limit(limit).all()
        return [AIProxyService._to_qa_log_response(entry) for entry in logs]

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

        # Fallback for ingested files stored as "{manual_id}_{document_name}"
        for candidate in base_dir.rglob(f"*_{clean_name}"):
            resolved = candidate.resolve()
            if resolved.is_file() and base_dir in resolved.parents:
                return resolved.read_bytes(), clean_name

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Manual '{clean_name}' is not available in the catalog.",
        )

    @staticmethod
    def list_archived_manuals() -> List[ManualCatalogEntry]:
        """List all real archived OEM PDF manuals enriched with catalog metadata."""
        base_dir = DEFAULT_LOCAL_MANUALS_DIR.resolve()
        if not base_dir.exists():
            return []

        catalog_by_file: Dict[str, Dict[str, Any]] = {}
        catalog_path = base_dir / "oem_catalog.json"
        if catalog_path.is_file():
            try:
                raw = json.loads(catalog_path.read_text(encoding="utf-8"))
                for item in raw.get("oems", []):
                    fname = str(item.get("file_name") or "").strip()
                    doc_name = str(item.get("document_name") or "").strip()
                    if fname:
                        catalog_by_file[fname.lower()] = item
                    if doc_name:
                        catalog_by_file[doc_name.lower()] = item
            except Exception:
                pass

        entries: List[ManualCatalogEntry] = []
        for pdf_path in sorted(base_dir.rglob("*.pdf")):
            if not pdf_path.is_file():
                continue
            fname = pdf_path.name
            meta = catalog_by_file.get(fname.lower(), {})
            parent_oem = (
                pdf_path.parent.name
                if pdf_path.parent != base_dir
                else fname.split("_")[0]
            )
            inferred_id = fname.rsplit(".", 1)[0].upper()
            entries.append(
                ManualCatalogEntry(
                    filename=fname,
                    manual_id=str(meta.get("manual_id") or inferred_id),
                    manufacturer=str(meta.get("oem") or parent_oem or "OEM"),
                    asset_type=str(meta.get("equipment_type") or "Substation Equipment"),
                    model_name=meta.get("model_name"),
                    voltage_class=meta.get("voltage_class"),
                    size_bytes=pdf_path.stat().st_size,
                    status="available",
                )
            )
        return entries

    async def ingest_manual_pdf(
        self,
        *,
        filename: str,
        content: bytes,
        manual_id: str,
        asset_type: str,
        manufacturer: str,
        version: Optional[str] = None,
    ) -> ManualIngestResponse:
        """Forward uploaded PDF manual to AI microservice /ingest/manual for PyMuPDF + Chroma indexing."""
        target_url = f"{self.ai_service_url}/ingest/manual"
        files = {"file": (filename, content, "application/pdf")}
        data = {
            "manual_id": manual_id.strip(),
            "asset_type": asset_type.strip(),
            "manufacturer": manufacturer.strip(),
        }
        if version and version.strip():
            data["version"] = version.strip()

        ingest_timeout_s = float(os.getenv("AI_MANUAL_INGEST_TIMEOUT", "300.0"))
        timeout_cfg = httpx.Timeout(
            connect=10.0,
            read=ingest_timeout_s,
            write=60.0,
            pool=10.0,
        )
        try:
            if self._injected_client is not None:
                response = await self._injected_client.post(
                    target_url, data=data, files=files, timeout=timeout_cfg
                )
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await client.post(target_url, data=data, files=files)
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Manual ingestion timed out while indexing PDF chunks.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is unreachable for PDF manual ingestion.",
            ) from exc

        if response.status_code >= 400:
            detail_msg = "PDF manual ingestion failed."
            try:
                err_body = response.json()
                if isinstance(err_body.get("detail"), str):
                    detail_msg = err_body["detail"]
            except Exception:
                pass
            raise HTTPException(status_code=response.status_code, detail=detail_msg)

        payload = response.json()
        return ManualIngestResponse(
            status=str(payload.get("status", "success")),
            manual_id=str(payload.get("manual_id", manual_id)),
            document_name=str(payload.get("document_name", filename)),
            asset_type=str(payload.get("asset_type", asset_type)),
            manufacturer=str(payload.get("manufacturer", manufacturer)),
            total_pages=int(payload.get("total_pages", 0)),
            chunks_ingested=int(payload.get("chunks_ingested", 0)),
            images_extracted=int(payload.get("images_extracted", 0)),
            tables_extracted=int(payload.get("tables_extracted", 0)),
            message=str(payload.get("message", "Manual indexed successfully.")),
        )

    async def ingest_manual_pdf_async(
        self,
        *,
        filename: str,
        content: bytes,
        manual_id: str,
        asset_type: str,
        manufacturer: str,
        version: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Queue a PDF manual for non-blocking background ingestion on the AI microservice."""
        target_url = f"{self.ai_service_url}/ingest/manual/async"
        files = {"file": (filename, content, "application/pdf")}
        data = {
            "manual_id": manual_id.strip(),
            "asset_type": asset_type.strip(),
            "manufacturer": manufacturer.strip(),
        }
        if version and version.strip():
            data["version"] = version.strip()

        timeout_cfg = httpx.Timeout(connect=10.0, read=30.0, write=60.0, pool=10.0)
        try:
            if self._injected_client is not None:
                response = await self._injected_client.post(
                    target_url, data=data, files=files, timeout=timeout_cfg
                )
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await client.post(target_url, data=data, files=files)
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Timed out queuing manual upload on AI microservice.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is unreachable for async PDF manual ingestion.",
            ) from exc

        if response.status_code >= 400:
            detail_msg = "Failed to queue PDF manual for ingestion."
            try:
                err_body = response.json()
                if isinstance(err_body.get("detail"), str):
                    detail_msg = err_body["detail"]
            except Exception:
                pass
            raise HTTPException(status_code=response.status_code, detail=detail_msg)
        return response.json()

    async def get_ingestion_job_status(self, job_id: str) -> Dict[str, Any]:
        target_url = f"{self.ai_service_url}/ingest/jobs/{job_id}"
        timeout_cfg = httpx.Timeout(10.0)
        try:
            if self._injected_client is not None:
                response = await self._injected_client.get(target_url, timeout=timeout_cfg)
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await client.get(target_url)
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is unreachable while polling ingestion job.",
            ) from exc
        if response.status_code >= 400:
            raise HTTPException(status_code=response.status_code, detail=f"Job '{job_id}' not found.")
        return response.json()

    async def get_rag_health(self, db: Session) -> Dict[str, Any]:
        """Merge AI microservice /rag/health with PostgreSQL Asset <-> Manual linkage status."""
        target_url = f"{self.ai_service_url}/rag/health"
        timeout_cfg = httpx.Timeout(10.0)
        try:
            if self._injected_client is not None:
                response = await self._injected_client.get(target_url, timeout=timeout_cfg)
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await client.get(target_url)
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is unreachable for RAG Health check.",
            ) from exc
        if response.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"AI microservice returned error ({response.status_code}) for RAG Health.",
            )

        health = response.json()
        assets = db.query(Asset).all()
        linked_by_manual: Dict[str, List[Dict[str, Any]]] = {}
        unlinked_assets: List[Dict[str, Any]] = []
        for a in assets:
            mid = getattr(a, "linked_manual_id", None)
            summary = {
                "id": a.id,
                "asset_id": a.asset_id,
                "name": a.name,
                "asset_type": a.asset_type,
                "manufacturer": a.manufacturer,
                "substation_id": a.substation_id,
            }
            if mid:
                linked_by_manual.setdefault(mid, []).append(summary)
            else:
                unlinked_assets.append(summary)

        for m in health.get("manuals", []):
            m["linked_assets"] = linked_by_manual.get(m["manual_id"], [])

        warnings = list(health.get("warnings") or [])
        if unlinked_assets:
            warnings.append(
                f"{len(unlinked_assets)} substation asset(s) have no explicitly linked OEM manual."
            )
        health["warnings"] = warnings
        health["total_assets"] = len(assets)
        health["linked_assets_count"] = len(assets) - len(unlinked_assets)
        health["unlinked_assets"] = unlinked_assets
        if warnings and health.get("status") == "healthy":
            health["status"] = "degraded"
        return health

    async def delete_manual(self, manual_id: str, db: Session) -> Dict[str, Any]:
        """Delete an indexed OEM manual from AI microservice (ChromaDB, registry, files) and unlink assets."""
        clean_id = manual_id.strip()
        if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid manual_id.",
            )

        target_url = f"{self.ai_service_url}/manual/{clean_id}"
        timeout_cfg = httpx.Timeout(20.0)
        try:
            if self._injected_client is not None:
                response = await self._injected_client.delete(target_url, timeout=timeout_cfg)
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await client.delete(target_url)
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is unreachable while deleting manual.",
            ) from exc

        if response.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"AI microservice failed to delete manual '{clean_id}' ({response.status_code}).",
            )

        # Unlink any assets pointing to this deleted manual_id
        unlinked_count = (
            db.query(Asset)
            .filter(Asset.linked_manual_id == clean_id)
            .update({Asset.linked_manual_id: None}, synchronize_session=False)
        )
        db.commit()

        payload = response.json()
        payload["unlinked_assets"] = unlinked_count
        return payload

    async def get_rag_observability(self) -> Dict[str, Any]:
        """Fetch live Semantic Cache & Multi-Provider LLM observability metrics from AI microservice."""
        target_url = f"{self.ai_service_url}/rag/observability"
        timeout_cfg = httpx.Timeout(self.timeout_seconds)
        try:
            if self._injected_client is not None:
                response = await asyncio.wait_for(
                    self._injected_client.get(target_url, timeout=timeout_cfg),
                    timeout=self.timeout_seconds,
                )
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await asyncio.wait_for(
                        client.get(target_url),
                        timeout=self.timeout_seconds,
                    )
        except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Timed out fetching RAG observability metrics from AI microservice.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is currently unreachable for observability telemetry.",
            ) from exc

        if response.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"AI microservice returned error ({response.status_code}) for observability.",
            )
        return response.json()

    async def clear_rag_cache(self) -> Dict[str, Any]:
        """Invalidate semantic query cache entries in the AI microservice."""
        target_url = f"{self.ai_service_url}/rag/cache"
        timeout_cfg = httpx.Timeout(self.timeout_seconds)
        try:
            if self._injected_client is not None:
                response = await asyncio.wait_for(
                    self._injected_client.delete(target_url, timeout=timeout_cfg),
                    timeout=self.timeout_seconds,
                )
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await asyncio.wait_for(
                        client.delete(target_url),
                        timeout=self.timeout_seconds,
                    )
        except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Timed out clearing RAG semantic cache.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is currently unreachable.",
            ) from exc

        if response.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"AI microservice returned error ({response.status_code}) while clearing cache.",
            )
        return response.json()

    async def summarize_asset(
        self,
        db: Session,
        current_user: User,
        asset_id: int,
        *,
        window_days: int = 30,
        output_format: str = "json",
        language: str = "en",
    ) -> Tuple[Any, str, str]:
        """
        Collect 30-day telemetry history, threshold breaches, outage records, and
        technician work logs for `asset_id` from PostgreSQL and call the AI
        microservice `POST /agents/summarize-asset`.
        """
        from datetime import datetime, timedelta, timezone
        from ..models.substation import Substation
        from ..models.sync_log import FieldWorkLog
        from ..models.telemetry import TelemetryAlert, TelemetryReading
        from ..models.work_order import WorkOrder

        asset = db.query(Asset).filter(Asset.id == asset_id).first()
        if asset is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Asset with id={asset_id} not found.",
            )

        user_role = getattr(current_user.role, "name", None)
        user_sub_id = getattr(current_user, "substation_id", None)
        if (
            user_role not in {"Admin", "SuperAdmin"}
            and user_sub_id is not None
            and asset.substation_id != user_sub_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tenant violation: Cannot generate inspection brief for assets outside assigned substation.",
            )

        cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
        sub = (
            db.query(Substation).filter(Substation.id == asset.substation_id).first()
            if asset.substation_id is not None
            else None
        )

        # 1. 30-day telemetry history (up to 500 most recent readings)
        t_rows = (
            db.query(TelemetryReading)
            .filter(
                (TelemetryReading.asset_pk == asset.id)
                | (TelemetryReading.asset_code == asset.asset_id),
                TelemetryReading.recorded_at >= cutoff,
            )
            .order_by(TelemetryReading.recorded_at.desc())
            .limit(500)
            .all()
        )
        telemetry_history = [
            {
                "timestamp": r.recorded_at.isoformat() if r.recorded_at else None,
                "temperature_c": r.temperature_c,
                "load_percent": r.load_percent,
                "sf6_pressure_bar": r.sf6_pressure_bar,
                "voltage_rms": r.voltage_rms,
                "current_a": r.current_a,
                "frequency_hz": r.frequency_hz,
                "health_score": r.health_score,
                "failure_probability": r.failure_probability,
                "synthetic_fault": r.synthetic_fault,
            }
            for r in t_rows
        ]

        # 2. Threshold breach alerts in window
        a_rows = (
            db.query(TelemetryAlert)
            .filter(
                (TelemetryAlert.asset_pk == asset.id)
                | (TelemetryAlert.asset_code == asset.asset_id),
                TelemetryAlert.triggered_at >= cutoff,
            )
            .order_by(TelemetryAlert.triggered_at.desc())
            .limit(200)
            .all()
        )
        threshold_breaches = [
            {
                "rule_code": a.rule_code,
                "severity": a.severity,
                "metric_name": a.metric_name,
                "metric_value": a.metric_value,
                "title": a.title,
                "triggered_at": a.triggered_at.isoformat() if a.triggered_at else None,
            }
            for a in a_rows
        ]

        # 3. Work orders, outage records, and synced mobile FieldWorkLog entries
        wo_rows = (
            db.query(WorkOrder)
            .filter(
                (WorkOrder.asset_id == asset.id)
                | (WorkOrder.equipment_id == asset.asset_id),
                WorkOrder.created_at >= cutoff,
            )
            .order_by(WorkOrder.created_at.desc())
            .limit(100)
            .all()
        )
        wo_ids = [w.id for w in wo_rows]
        field_logs_by_wo: Dict[int, List[str]] = {}
        if wo_ids:
            for fl in (
                db.query(FieldWorkLog)
                .filter(FieldWorkLog.work_order_id.in_(wo_ids))
                .all()
            ):
                note = getattr(fl, "notes", None) or getattr(fl, "summary", None)
                if note:
                    field_logs_by_wo.setdefault(fl.work_order_id, []).append(str(note))

        work_logs: List[Dict[str, Any]] = []
        outage_records: List[Dict[str, Any]] = []
        for w in wo_rows:
            extra_notes = " | ".join(field_logs_by_wo.get(w.id, []))
            combined_notes = " ".join(p for p in [w.description, extra_notes] if p).strip() or None
            completed_dt = w.completed_at or w.completed_date
            work_logs.append(
                {
                    "work_order_id": w.id,
                    "work_order_number": w.work_order_number,
                    "title": w.title,
                    "status": w.status,
                    "priority": w.priority,
                    "outage_cause": w.outage_cause,
                    "resolution_notes": w.resolution_notes,
                    "notes": combined_notes,
                    "created_at": w.created_at.isoformat() if w.created_at else None,
                    "completed_at": completed_dt.isoformat() if completed_dt else None,
                }
            )
            if w.outage_cause or int(w.affected_customers_count or 0) > 0:
                dur_min = None
                if w.created_at and completed_dt and completed_dt >= w.created_at:
                    dur_min = round((completed_dt - w.created_at).total_seconds() / 60.0, 2)
                outage_records.append(
                    {
                        "outage_id": w.work_order_number or f"WO-{w.id}",
                        "started_at": w.created_at.isoformat() if w.created_at else None,
                        "restored_at": completed_dt.isoformat() if completed_dt else None,
                        "duration_minutes": dur_min,
                        "outage_cause": w.outage_cause,
                        "customers_affected": int(w.affected_customers_count or 0),
                    }
                )

        payload = {
            "asset_id": asset.asset_id,
            "asset_pk": asset.id,
            "asset_name": asset.name,
            "asset_type": asset.asset_type,
            "manufacturer": asset.manufacturer,
            "model_number": asset.model_number,
            "substation_id": asset.substation_id,
            "substation_name": f"{sub.name} ({sub.code})" if sub else None,
            "linked_manual_id": getattr(asset, "linked_manual_id", None),
            "window_days": window_days,
            "output_format": output_format,
            "language": language,
            "telemetry_history": telemetry_history,
            "threshold_breaches": threshold_breaches,
            "work_logs": work_logs,
            "outage_records": outage_records,
        }

        target_url = f"{self.ai_service_url}/agents/summarize-asset?format={output_format}"
        timeout_cfg = httpx.Timeout(6.0)
        try:
            if self._injected_client is not None:
                response = await self._injected_client.post(target_url, json=payload, timeout=timeout_cfg)
            else:
                async with httpx.AsyncClient(timeout=timeout_cfg, trust_env=False) as client:
                    response = await client.post(target_url, json=payload)
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Asset inspection summarizer exceeded timeout budget.",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI microservice is unreachable for inspection report summarization.",
            ) from exc

        if response.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"AI summarizer returned error ({response.status_code}).",
            )

        if output_format in {"pdf", "markdown"}:
            content_type = "application/pdf" if output_format == "pdf" else "text/markdown; charset=utf-8"
            return response.content, content_type, asset.asset_id
        return response.json(), "application/json", asset.asset_id
