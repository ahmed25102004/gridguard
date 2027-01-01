from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.media_attachment import MediaAttachment
from ..models.user import User
from ..models.work_order import WorkOrder
from ..schemas.media import (
    MediaAttachmentResponse,
    PresignedDownloadResponse,
    PresignedUploadRequest,
    PresignedUploadResponse,
    WorkOrderAttachmentLinkRequest,
    WorkOrderAttachmentListResponse,
)
from ..services.audit_service import extract_client_ip, record_audit_event
from ..services.storage_service import (
    PRESIGNED_DOWNLOAD_EXPIRY_SECONDS,
    PRESIGNED_UPLOAD_EXPIRY_SECONDS,
    MediaStorageError,
    StorageService,
    get_storage_service,
)

router = APIRouter(tags=["Substation Media Storage"])


def _get_work_order_or_404(db: Session, work_order_id: int) -> WorkOrder:
    work_order = db.query(WorkOrder).filter(WorkOrder.id == work_order_id).first()
    if not work_order:
        exists_other = (
            db.query(WorkOrder.id)
            .filter(WorkOrder.id == work_order_id)
            .execution_options(skip_tenant_scope=True)
            .first()
        )
        if exists_other is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Access forbidden: work order belongs to a different substation."
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"WorkOrder with ID {work_order_id} not found.",
        )
    return work_order


def _authorize_work_order_media_access(user: User, work_order: WorkOrder) -> None:
    """
    Enforces substation-scoped RBAC for work order media uploads and downloads:
    - Admin / SuperAdmin: global access across all substations.
    - Technician: strictly limited to work orders assigned to their substation
      (`work_order.substation_id == user.substation_id`). If a technician has no
      substation_id configured, falls back to explicit assignment
      (`work_order.assigned_to_id == user.id`).
    - Engineer / other roles: scoped to their substation if `user.substation_id`
      is set; otherwise unrestricted.
    """
    role_name = getattr(user.role, "name", None)
    if role_name in {"Admin", "SuperAdmin"}:
        return

    user_substation_id = getattr(user, "substation_id", None)

    if role_name == "Technician":
        if user_substation_id is not None:
            if work_order.substation_id != user_substation_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "Access forbidden: technicians may only upload or access media "
                        "for work orders assigned to their substation."
                    ),
                )
            return

        if work_order.assigned_to_id != user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Access forbidden: technician has no substation scope and is not "
                    "assigned to this work order."
                ),
            )
        return

    if user_substation_id is not None and work_order.substation_id != user_substation_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: work order belongs to a different substation.",
        )


def _serialize_attachment(
    attachment: MediaAttachment,
    storage: StorageService,
    expires_in: int = PRESIGNED_DOWNLOAD_EXPIRY_SECONDS,
) -> MediaAttachmentResponse:
    download_url = storage.generate_presigned_download_url(
        attachment.file_path,
        expires_in=expires_in,
        download_filename=attachment.original_filename,
    )
    thumbnail_url: Optional[str] = None
    if attachment.thumbnail_path:
        thumbnail_url = storage.generate_presigned_download_url(
            attachment.thumbnail_path,
            expires_in=expires_in,
        )

    return MediaAttachmentResponse(
        id=attachment.id,
        file_id=attachment.file_id,
        work_order_id=attachment.work_order_id,
        substation_id=attachment.substation_id,
        uploaded_by_id=attachment.uploaded_by_id,
        original_filename=attachment.original_filename,
        content_type=attachment.content_type,
        file_path=attachment.file_path,
        thumbnail_path=attachment.thumbnail_path,
        file_size=attachment.file_size,
        sha256_checksum=attachment.sha256_checksum,
        description=attachment.description,
        created_at=attachment.created_at,
        download_url=download_url,
        thumbnail_url=thumbnail_url,
        url_expires_in=expires_in,
    )


@router.post(
    "/media/presigned-upload",
    response_model=PresignedUploadResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate Pre-signed MinIO/S3 Upload URL (PUT)",
    description=(
        "Generates a 15-minute pre-signed PUT URL restricted to image/jpeg, "
        "image/png, or application/pdf (<= 10MB). Technicians are strictly "
        "scoped to work orders assigned to their substation."
    ),
)
def create_presigned_upload_url(
    payload: PresignedUploadRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage_service),
):
    work_order = _get_work_order_or_404(db, payload.work_order_id)
    _authorize_work_order_media_access(current_user, work_order)

    try:
        result = storage.generate_presigned_upload_url(
            work_order_id=work_order.id,
            filename=payload.filename,
            content_type=payload.content_type,
            file_size=payload.file_size,
            expires_in=PRESIGNED_UPLOAD_EXPIRY_SECONDS,
        )
    except MediaStorageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return PresignedUploadResponse(**result)


@router.post(
    "/work-orders/{work_order_id}/attachments",
    response_model=MediaAttachmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Link Uploaded Media Object to a Work Order",
    description=(
        "Verifies the uploaded object in MinIO (existence, <= 10MB size, magic-byte MIME "
        "integrity, SHA-256 checksum), generates a Pillow thumbnail for images, and records "
        "the MediaAttachment linked to the WorkOrder."
    ),
)
def link_work_order_attachment(
    work_order_id: int,
    payload: WorkOrderAttachmentLinkRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage_service),
):
    work_order = _get_work_order_or_404(db, work_order_id)
    _authorize_work_order_media_access(current_user, work_order)

    existing = (
        db.query(MediaAttachment)
        .filter(MediaAttachment.file_id == payload.file_id)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Attachment with file_id '{payload.file_id}' is already linked.",
        )

    try:
        verified = storage.verify_and_process_uploaded_object(
            work_order_id=work_order.id,
            file_id=payload.file_id,
            file_path=payload.file_path,
            declared_content_type=payload.content_type,
            expected_sha256=payload.expected_sha256,
        )
    except MediaStorageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    attachment = MediaAttachment(
        file_id=payload.file_id,
        work_order_id=work_order.id,
        substation_id=work_order.substation_id,
        uploaded_by_id=current_user.id,
        original_filename=payload.original_filename,
        content_type=verified.content_type,
        file_path=payload.file_path,
        thumbnail_path=verified.thumbnail_path,
        file_size=verified.file_size,
        sha256_checksum=verified.sha256_checksum,
        description=payload.description,
    )
    db.add(attachment)
    db.commit()
    db.refresh(attachment)

    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="WORK_ORDER_ATTACHMENT_ADD",
        asset_id=work_order.asset_id,
        substation_id=work_order.substation_id,
        work_order_id=work_order.id,
        ip_address=extract_client_ip(request),
        after_values={
            "file_id": attachment.file_id,
            "file_path": attachment.file_path,
            "thumbnail_path": attachment.thumbnail_path,
            "content_type": attachment.content_type,
            "file_size": attachment.file_size,
            "sha256_checksum": attachment.sha256_checksum,
        },
        details=f"Linked attachment '{attachment.original_filename}' ({attachment.file_id}) to work order #{work_order.id}",
    )

    try:
        return _serialize_attachment(attachment, storage)
    except MediaStorageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get(
    "/work-orders/{work_order_id}/attachments",
    response_model=WorkOrderAttachmentListResponse,
    summary="List Work Order Attachments with Pre-signed Download URLs",
)
def list_work_order_attachments(
    work_order_id: int,
    expires_in: int = Query(
        default=PRESIGNED_DOWNLOAD_EXPIRY_SECONDS,
        ge=60,
        le=3600,
        description="Pre-signed GET URL expiration in seconds (60-3600)",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage_service),
):
    work_order = _get_work_order_or_404(db, work_order_id)
    _authorize_work_order_media_access(current_user, work_order)

    records = (
        db.query(MediaAttachment)
        .filter(MediaAttachment.work_order_id == work_order.id)
        .order_by(MediaAttachment.created_at.desc())
        .all()
    )

    try:
        serialized = [_serialize_attachment(item, storage, expires_in=expires_in) for item in records]
    except MediaStorageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return WorkOrderAttachmentListResponse(
        work_order_id=work_order.id,
        total=len(serialized),
        attachments=serialized,
    )


@router.get(
    "/media/{file_id}/download-url",
    response_model=PresignedDownloadResponse,
    summary="Generate Pre-signed Download URL (GET) for Media & Thumbnail",
)
def get_media_download_url(
    file_id: str,
    expires_in: int = Query(
        default=PRESIGNED_DOWNLOAD_EXPIRY_SECONDS,
        ge=60,
        le=3600,
        description="Pre-signed GET URL expiration in seconds (60-3600)",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage_service),
):
    attachment = (
        db.query(MediaAttachment).filter(MediaAttachment.file_id == file_id).first()
    )
    if not attachment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Media attachment '{file_id}' not found.",
        )

    work_order = _get_work_order_or_404(db, attachment.work_order_id)
    _authorize_work_order_media_access(current_user, work_order)

    try:
        download_url = storage.generate_presigned_download_url(
            attachment.file_path,
            expires_in=expires_in,
            download_filename=attachment.original_filename,
        )
        thumbnail_url: Optional[str] = None
        if attachment.thumbnail_path:
            thumbnail_url = storage.generate_presigned_download_url(
                attachment.thumbnail_path,
                expires_in=expires_in,
            )
    except MediaStorageError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return PresignedDownloadResponse(
        file_id=attachment.file_id,
        work_order_id=attachment.work_order_id,
        content_type=attachment.content_type,
        file_size=attachment.file_size,
        sha256_checksum=attachment.sha256_checksum,
        download_url=download_url,
        thumbnail_url=thumbnail_url,
        expires_in=expires_in,
    )


@router.delete(
    "/work-orders/{work_order_id}/attachments/{file_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a Work Order Media Attachment",
)
def delete_work_order_attachment(
    work_order_id: int,
    file_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: StorageService = Depends(get_storage_service),
):
    work_order = _get_work_order_or_404(db, work_order_id)
    _authorize_work_order_media_access(current_user, work_order)

    attachment = (
        db.query(MediaAttachment)
        .filter(
            MediaAttachment.work_order_id == work_order.id,
            MediaAttachment.file_id == file_id,
        )
        .first()
    )
    if not attachment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Attachment '{file_id}' not found on work order #{work_order_id}.",
        )

    role_name = getattr(current_user.role, "name", None)
    if role_name == "Technician" and attachment.uploaded_by_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Technicians may only delete attachments they uploaded themselves.",
        )

    before_snapshot = {
        "file_id": attachment.file_id,
        "file_path": attachment.file_path,
        "thumbnail_path": attachment.thumbnail_path,
        "file_size": attachment.file_size,
        "sha256_checksum": attachment.sha256_checksum,
    }

    storage.delete_attachment_objects(attachment.file_path, attachment.thumbnail_path)
    db.delete(attachment)
    db.commit()

    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="WORK_ORDER_ATTACHMENT_DELETE",
        asset_id=work_order.asset_id,
        substation_id=work_order.substation_id,
        work_order_id=work_order.id,
        ip_address=extract_client_ip(request),
        before_values=before_snapshot,
        details=f"Deleted attachment '{file_id}' from work order #{work_order.id}",
    )
    return None
