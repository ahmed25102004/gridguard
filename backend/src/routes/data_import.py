from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.data_import import ImportBatch
from ..models.user import User
from ..services.audit_service import extract_client_ip, record_audit_event
from ..services.data_import_service import VALID_ENTITY_TYPES, DataImportService
from .assets import _get_user_substation_scope
from .work_orders import require_roles

router = APIRouter(
    prefix="/api/v1/imports",
    tags=["Station Data Onboarding & Quality"],
)

MAX_IMPORT_FILE_BYTES = 25 * 1024 * 1024  # 25 MB CSV/XLSX limit


@router.post(
    "/preview-headers",
    summary="Inspect CSV/Excel Headers & Suggest Column Mapping",
)
async def preview_import_headers(
    entity_type: str = Form(..., description="assets | telemetry | fault_logs"),
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    if entity_type not in VALID_ENTITY_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"entity_type must be one of {sorted(VALID_ENTITY_TYPES)}.",
        )
    content = await file.read()
    if len(content) > MAX_IMPORT_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Import file exceeds 25MB limit.",
        )
    try:
        return DataImportService.preview_file(file.filename or "upload.csv", content, entity_type)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post(
    "/execute",
    summary="Execute Station Data Import (Dry-Run or Commit)",
)
async def execute_station_import(
    request: Request,
    entity_type: str = Form(..., description="assets | telemetry | fault_logs"),
    dry_run: bool = Form(default=True),
    column_mapping_json: Optional[str] = Form(default=None),
    substation_id: Optional[int] = Form(default=None),
    timezone_offset_hours: float = Form(default=0.0),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    if entity_type not in VALID_ENTITY_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"entity_type must be one of {sorted(VALID_ENTITY_TYPES)}.",
        )

    scoped_sub = _get_user_substation_scope(current_user)
    if scoped_sub is not None:
        if substation_id is not None and substation_id != scoped_sub:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot import data into a substation outside your assigned scope.",
            )
        substation_id = scoped_sub

    mapping: Optional[Dict[str, str]] = None
    if column_mapping_json:
        try:
            mapping = json.loads(column_mapping_json)
            if not isinstance(mapping, dict):
                raise ValueError("column_mapping_json must be a JSON object")
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid column_mapping_json: {exc}",
            ) from exc

    content = await file.read()
    if len(content) > MAX_IMPORT_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Import file exceeds 25MB limit.",
        )

    try:
        result = DataImportService.execute_import(
            db,
            entity_type=entity_type,
            filename=file.filename or "upload.csv",
            content=content,
            column_mapping=mapping,
            dry_run=dry_run,
            uploaded_by_id=current_user.id,
            default_substation_id=substation_id,
            timezone_offset_hours=timezone_offset_hours,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not dry_run:
        record_audit_event(
            db,
            user_id=current_user.id,
            action_type="STATION_DATA_IMPORT",
            substation_id=substation_id,
            ip_address=extract_client_ip(request),
            after_values={
                "batch_id": result["batch_id"],
                "entity_type": entity_type,
                "filename": result["filename"],
                "inserted_count": result["inserted_count"],
                "rejected_rows": result["rejected_rows"],
                "skipped_duplicates": result["skipped_duplicates"],
            },
            details=f"Imported {result['inserted_count']} {entity_type} rows via batch {result['batch_id']}",
        )

    return result


@router.get(
    "/batches",
    summary="List Historical Station Data Import Batches",
)
def list_import_batches(
    limit: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
) -> List[Dict[str, Any]]:
    q = db.query(ImportBatch)
    scoped_sub = _get_user_substation_scope(current_user)
    if scoped_sub is not None:
        q = q.filter(ImportBatch.substation_id == scoped_sub)

    batches = q.order_by(ImportBatch.created_at.desc()).limit(limit).all()
    return [
        {
            "batch_id": b.batch_id,
            "entity_type": b.entity_type,
            "filename": b.filename,
            "file_sha256": b.file_sha256,
            "substation_id": b.substation_id,
            "status": b.status,
            "total_rows": b.total_rows,
            "valid_rows": b.valid_rows,
            "rejected_rows": b.rejected_rows,
            "inserted_count": b.inserted_count,
            "skipped_duplicates": b.skipped_duplicates,
            "created_at": b.created_at.isoformat() if b.created_at else None,
            "rolled_back_at": b.rolled_back_at.isoformat() if b.rolled_back_at else None,
        }
        for b in batches
    ]


@router.post(
    "/batches/{batch_id}/rollback",
    summary="Atomically Roll Back a Committed Import Batch",
)
def rollback_import_batch(
    batch_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    batch = db.query(ImportBatch).filter(ImportBatch.batch_id == batch_id).first()
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Import batch '{batch_id}' not found.",
        )

    scoped_sub = _get_user_substation_scope(current_user)
    if scoped_sub is not None and batch.substation_id != scoped_sub:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot roll back an import batch from another substation.",
        )

    try:
        res = DataImportService.rollback_batch(db, batch_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="STATION_DATA_IMPORT_ROLLBACK",
        substation_id=batch.substation_id,
        ip_address=extract_client_ip(request),
        after_values=res,
        details=f"Rolled back import batch {batch_id} ({res['deleted_count']} records removed)",
    )
    return res


@router.get(
    "/data-quality",
    summary="Station Data Quality Dashboard Metrics",
)
def get_station_data_quality(
    substation_id: Optional[int] = Query(default=None, ge=1),
    gap_threshold_minutes: int = Query(default=120, ge=5, le=10080),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scoped_sub = _get_user_substation_scope(current_user)
    effective_sub = scoped_sub if scoped_sub is not None else substation_id
    return DataImportService.compute_data_quality(
        db,
        substation_id=effective_sub,
        gap_threshold_minutes=gap_threshold_minutes,
    )
