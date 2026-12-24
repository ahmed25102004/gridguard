from datetime import datetime
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


ALLOWED_MIME_TYPES = ("image/jpeg", "image/png", "application/pdf")
MAX_ATTACHMENT_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB

AllowedMimeType = Literal["image/jpeg", "image/png", "application/pdf"]


class PresignedUploadRequest(BaseModel):
    """Request payload for generating a time-limited MinIO/S3 PUT upload URL."""

    work_order_id: int = Field(..., gt=0, description="Target work order ID")
    filename: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Original filename (e.g. transformer_bushing.jpg)",
    )
    content_type: AllowedMimeType = Field(
        ...,
        description="Strictly permitted MIME type: image/jpeg, image/png, or application/pdf",
    )
    file_size: int = Field(
        ...,
        gt=0,
        le=MAX_ATTACHMENT_SIZE_BYTES,
        description="Expected file size in bytes (capped at 10MB)",
    )

    @field_validator("filename")
    @classmethod
    def sanitize_filename(cls, value: str) -> str:
        cleaned = value.strip().replace("\\", "/").split("/")[-1]
        if not cleaned or cleaned in {".", ".."}:
            raise ValueError("Invalid filename")
        return cleaned


class PresignedUploadResponse(BaseModel):
    """Pre-signed PUT URL response returned to web/mobile clients."""

    file_id: str = Field(..., description="Unique media object identifier (UUID)")
    work_order_id: int
    file_path: str = Field(..., description="S3/MinIO object key")
    content_type: AllowedMimeType
    max_file_size: int = Field(default=MAX_ATTACHMENT_SIZE_BYTES)
    upload_url: str = Field(..., description="Pre-signed PUT URL for direct upload")
    expires_in: int = Field(..., description="URL expiration time in seconds (900 = 15 min)")
    required_headers: Dict[str, str] = Field(
        default_factory=dict,
        description="Headers that must be sent with the HTTP PUT request",
    )


class WorkOrderAttachmentLinkRequest(BaseModel):
    """Payload to link an uploaded MinIO object to a WorkOrder and run server-side verification."""

    file_id: str = Field(..., min_length=8, max_length=64)
    file_path: str = Field(..., min_length=3, max_length=512)
    original_filename: str = Field(..., min_length=1, max_length=255)
    content_type: AllowedMimeType
    expected_sha256: Optional[str] = Field(
        default=None,
        min_length=64,
        max_length=64,
        description="Optional client-computed SHA-256 hex digest for integrity verification",
    )
    description: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Optional inspection note or caption",
    )

    @field_validator("expected_sha256")
    @classmethod
    def validate_sha256_hex(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip().lower()
        if len(normalized) != 64 or any(c not in "0123456789abcdef" for c in normalized):
            raise ValueError("expected_sha256 must be a valid 64-character hex string")
        return normalized


class MediaAttachmentResponse(BaseModel):
    """Serialized MediaAttachment record with pre-signed GET download & thumbnail URLs."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    file_id: str
    work_order_id: int
    substation_id: Optional[int] = None
    uploaded_by_id: Optional[int] = None
    original_filename: str
    content_type: str
    file_path: str
    thumbnail_path: Optional[str] = None
    file_size: int
    sha256_checksum: str
    description: Optional[str] = None
    created_at: datetime
    download_url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    url_expires_in: Optional[int] = None


class PresignedDownloadResponse(BaseModel):
    """On-demand pre-signed GET URLs for downloading an attachment and its thumbnail."""

    file_id: str
    work_order_id: int
    content_type: str
    file_size: int
    sha256_checksum: str
    download_url: str
    thumbnail_url: Optional[str] = None
    expires_in: int


class WorkOrderAttachmentListResponse(BaseModel):
    """Collection of attachments linked to a specific work order."""

    work_order_id: int
    total: int
    attachments: List[MediaAttachmentResponse]
