from __future__ import annotations

import hashlib
import io
import logging
import os
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

ALLOWED_MIME_TYPES = frozenset({"image/jpeg", "image/png", "application/pdf"})
IMAGE_MIME_TYPES = frozenset({"image/jpeg", "image/png"})
MIME_EXTENSIONS: Dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "application/pdf": ".pdf",
}

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB hard cap
PRESIGNED_UPLOAD_EXPIRY_SECONDS = 900  # 15 minutes
PRESIGNED_DOWNLOAD_EXPIRY_SECONDS = 900  # 15 minutes
THUMBNAIL_MAX_DIMENSIONS: Tuple[int, int] = (320, 320)


class MediaStorageError(Exception):
    """Base exception for media storage operations."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class MediaValidationError(MediaStorageError):
    """Raised when MIME type, object path, or image payload is invalid."""

    def __init__(self, message: str, status_code: int = 415) -> None:
        super().__init__(message, status_code=status_code)


class MediaSizeExceededError(MediaStorageError):
    """Raised when an attachment exceeds the 10MB cap or is empty."""

    def __init__(self, message: str, status_code: int = 413) -> None:
        super().__init__(message, status_code=status_code)


class MediaNotFoundError(MediaStorageError):
    """Raised when an object does not exist in MinIO / S3."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404)


class MediaIntegrityError(MediaStorageError):
    """Raised when the computed SHA-256 checksum does not match client metadata."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=422)


@dataclass(frozen=True)
class VerifiedMediaObject:
    """Result of server-side verification and thumbnail generation."""

    file_size: int
    sha256_checksum: str
    content_type: str
    thumbnail_path: Optional[str]


def detect_mime_from_bytes(data: bytes) -> Optional[str]:
    """
    Inspects file magic bytes to verify true media type rather than trusting
    client-supplied Content-Type headers or file extensions.
    """
    if len(data) < 5:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:5] == b"%PDF-":
        return "application/pdf"
    return None


def generate_image_thumbnail(
    image_bytes: bytes,
    max_size: Tuple[int, int] = THUMBNAIL_MAX_DIMENSIONS,
    quality: int = 82,
) -> bytes:
    """
    Generates a normalized RGB JPEG thumbnail using Pillow.
    Applies EXIF orientation correction so mobile inspection photos display upright.
    """
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                background = Image.new("RGB", img.size, (255, 255, 255))
                if img.mode == "P":
                    img = img.convert("RGBA")
                background.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")

            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=quality, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise MediaValidationError(
            f"Uploaded image could not be decoded for thumbnail generation: {exc}",
            status_code=422,
        ) from exc


class StorageService:
    """
    MinIO / S3-compatible object storage service for GridGuard substation
    inspection media, pre-signed PUT/GET URLs, integrity verification,
    and Pillow thumbnail generation.
    """

    def __init__(
        self,
        *,
        endpoint_url: Optional[str] = None,
        public_endpoint_url: Optional[str] = None,
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        bucket_name: Optional[str] = None,
        region_name: Optional[str] = None,
        s3_client: Optional[Any] = None,
        public_s3_client: Optional[Any] = None,
    ) -> None:
        self.endpoint_url = endpoint_url or os.getenv("MINIO_ENDPOINT", "http://localhost:9000")
        self.public_endpoint_url = (
            public_endpoint_url
            or os.getenv("MINIO_PUBLIC_ENDPOINT")
            or self.endpoint_url
        )
        self.access_key = access_key or os.getenv("MINIO_ACCESS_KEY", os.getenv("MINIO_ROOT_USER", "gridguard_minio"))
        self.secret_key = secret_key or os.getenv("MINIO_SECRET_KEY", os.getenv("MINIO_ROOT_PASSWORD", "gridguard_minio_secret"))
        self.bucket_name = bucket_name or os.getenv("MINIO_BUCKET_NAME", "gridguard-inspections")
        self.region_name = region_name or os.getenv("MINIO_REGION", "us-east-1")

        self._s3_client = s3_client
        self._public_s3_client = public_s3_client
        self._bucket_verified = False

    def _build_client(self, endpoint: str) -> Any:
        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            region_name=self.region_name,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
            ),
        )

    @property
    def client(self) -> Any:
        if self._s3_client is None:
            self._s3_client = self._build_client(self.endpoint_url)
        return self._s3_client

    @property
    def public_client(self) -> Any:
        if self._public_s3_client is not None:
            return self._public_s3_client
        if self._s3_client is not None and self.public_endpoint_url == self.endpoint_url:
            return self._s3_client
        if self.public_endpoint_url == self.endpoint_url:
            return self.client
        self._public_s3_client = self._build_client(self.public_endpoint_url)
        return self._public_s3_client

    @staticmethod
    def validate_mime_type(content_type: str) -> str:
        normalized = (content_type or "").strip().lower()
        if normalized not in ALLOWED_MIME_TYPES:
            raise MediaValidationError(
                f"Unsupported MIME type '{content_type}'. Allowed types: {sorted(ALLOWED_MIME_TYPES)}.",
                status_code=415,
            )
        return normalized

    @staticmethod
    def validate_file_size(file_size: int) -> int:
        if file_size <= 0:
            raise MediaSizeExceededError(
                "Attachment file size must be greater than 0 bytes.",
                status_code=400,
            )
        if file_size > MAX_FILE_SIZE_BYTES:
            raise MediaSizeExceededError(
                f"Attachment exceeds maximum allowed size of {MAX_FILE_SIZE_BYTES} bytes (10MB).",
                status_code=413,
            )
        return file_size

    @staticmethod
    def build_object_key(work_order_id: int, file_id: str, content_type: str) -> str:
        ext = MIME_EXTENSIONS[StorageService.validate_mime_type(content_type)]
        return f"work-orders/{work_order_id}/{file_id}{ext}"

    @staticmethod
    def build_thumbnail_key(work_order_id: int, file_id: str) -> str:
        return f"thumbnails/{work_order_id}/{file_id}.jpg"

    def ensure_bucket(self) -> None:
        """Creates the inspection media bucket in MinIO if it does not already exist."""
        if self._bucket_verified:
            return
        try:
            self.client.head_bucket(Bucket=self.bucket_name)
            self._bucket_verified = True
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"404", "NoSuchBucket", "NotFound"}:
                try:
                    self.client.create_bucket(Bucket=self.bucket_name)
                    self._bucket_verified = True
                    logger.info("Created MinIO bucket '%s'", self.bucket_name)
                except ClientError as create_exc:
                    create_code = str(create_exc.response.get("Error", {}).get("Code", ""))
                    if create_code in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                        self._bucket_verified = True
                    else:
                        raise MediaStorageError(
                            f"Failed to create storage bucket '{self.bucket_name}': {create_exc}",
                            status_code=503,
                        ) from create_exc
            else:
                raise MediaStorageError(
                    f"Storage bucket verification failed: {exc}",
                    status_code=503,
                ) from exc

    def generate_presigned_upload_url(
        self,
        *,
        work_order_id: int,
        filename: str,
        content_type: str,
        file_size: int,
        expires_in: int = PRESIGNED_UPLOAD_EXPIRY_SECONDS,
    ) -> Dict[str, Any]:
        """
        Generates a 15-minute pre-signed PUT URL restricted to the validated
        MIME type and exact ContentLength (<= 10MB).
        """
        normalized_mime = self.validate_mime_type(content_type)
        validated_size = self.validate_file_size(file_size)
        self.ensure_bucket()

        file_id = uuid.uuid4().hex
        file_path = self.build_object_key(work_order_id, file_id, normalized_mime)

        params = {
            "Bucket": self.bucket_name,
            "Key": file_path,
            "ContentType": normalized_mime,
            "ContentLength": validated_size,
        }
        try:
            upload_url = self.public_client.generate_presigned_url(
                ClientMethod="put_object",
                Params=params,
                ExpiresIn=expires_in,
                HttpMethod="PUT",
            )
        except Exception as exc:
            raise MediaStorageError(
                f"Failed to generate pre-signed upload URL: {exc}",
                status_code=503,
            ) from exc

        return {
            "file_id": file_id,
            "work_order_id": work_order_id,
            "file_path": file_path,
            "content_type": normalized_mime,
            "max_file_size": MAX_FILE_SIZE_BYTES,
            "upload_url": upload_url,
            "expires_in": expires_in,
            "required_headers": {
                "Content-Type": normalized_mime,
            },
        }

    def verify_and_process_uploaded_object(
        self,
        *,
        work_order_id: int,
        file_id: str,
        file_path: str,
        declared_content_type: str,
        expected_sha256: Optional[str] = None,
    ) -> VerifiedMediaObject:
        """
        Verifies an object uploaded via pre-signed PUT:
        1. Enforces strict object key prefix matching work_order_id and file_id.
        2. Confirms object exists in MinIO and actual size is within (0, 10MB].
        3. Validates true MIME type via magic bytes (deletes spoofed uploads).
        4. Computes SHA-256 checksum (verifies against expected_sha256 if given).
        5. Generates and stores a Pillow JPEG thumbnail for JPEG/PNG images.
        """
        normalized_mime = self.validate_mime_type(declared_content_type)
        expected_key = self.build_object_key(work_order_id, file_id, normalized_mime)
        if file_path != expected_key:
            raise MediaValidationError(
                f"Invalid file_path for work order #{work_order_id} and file_id '{file_id}'.",
                status_code=400,
            )

        self.ensure_bucket()

        # 1. Confirm object exists and check declared size before reading body
        try:
            head = self.client.head_object(Bucket=self.bucket_name, Key=file_path)
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"404", "NoSuchKey", "NotFound"}:
                raise MediaNotFoundError(
                    f"Uploaded media object '{file_path}' not found in storage."
                ) from exc
            raise MediaStorageError(
                f"Failed to inspect media object '{file_path}': {exc}",
                status_code=503,
            ) from exc

        reported_size = int(head.get("ContentLength", 0))
        if reported_size <= 0 or reported_size > MAX_FILE_SIZE_BYTES:
            self.delete_object(file_path)
            raise MediaSizeExceededError(
                f"Uploaded object size ({reported_size} bytes) violates the 10MB attachment limit.",
                status_code=413 if reported_size > MAX_FILE_SIZE_BYTES else 400,
            )

        # 2. Fetch payload bytes for magic-byte inspection, SHA-256, and thumbnailing
        try:
            obj = self.client.get_object(Bucket=self.bucket_name, Key=file_path)
            body = obj["Body"].read()
        except ClientError as exc:
            raise MediaStorageError(
                f"Failed to read uploaded media object '{file_path}': {exc}",
                status_code=503,
            ) from exc

        actual_size = len(body)
        if actual_size <= 0 or actual_size > MAX_FILE_SIZE_BYTES:
            self.delete_object(file_path)
            raise MediaSizeExceededError(
                f"Uploaded object size ({actual_size} bytes) violates the 10MB attachment limit.",
                status_code=413 if actual_size > MAX_FILE_SIZE_BYTES else 400,
            )

        # 3. Magic-byte MIME verification
        detected_mime = detect_mime_from_bytes(body)
        if detected_mime is None or detected_mime not in ALLOWED_MIME_TYPES:
            self.delete_object(file_path)
            raise MediaValidationError(
                "Uploaded file bytes do not match an allowed format (JPEG, PNG, or PDF).",
                status_code=415,
            )
        if detected_mime != normalized_mime:
            self.delete_object(file_path)
            raise MediaValidationError(
                f"MIME type mismatch: declared '{normalized_mime}', but file signature is '{detected_mime}'.",
                status_code=415,
            )

        # 4. SHA-256 cryptographic integrity checksum
        sha256_hex = hashlib.sha256(body).hexdigest()
        if expected_sha256 and sha256_hex != expected_sha256.lower():
            raise MediaIntegrityError(
                "SHA-256 checksum mismatch between uploaded object and expected_sha256."
            )

        # 5. Thumbnail generation for images
        thumbnail_path: Optional[str] = None
        if detected_mime in IMAGE_MIME_TYPES:
            thumb_bytes = generate_image_thumbnail(body)
            thumbnail_path = self.build_thumbnail_key(work_order_id, file_id)
            try:
                self.client.put_object(
                    Bucket=self.bucket_name,
                    Key=thumbnail_path,
                    Body=thumb_bytes,
                    ContentType="image/jpeg",
                    ContentLength=len(thumb_bytes),
                )
            except ClientError as exc:
                raise MediaStorageError(
                    f"Failed to store generated thumbnail '{thumbnail_path}': {exc}",
                    status_code=503,
                ) from exc

        return VerifiedMediaObject(
            file_size=actual_size,
            sha256_checksum=sha256_hex,
            content_type=detected_mime,
            thumbnail_path=thumbnail_path,
        )

    def generate_presigned_download_url(
        self,
        object_key: str,
        *,
        expires_in: int = PRESIGNED_DOWNLOAD_EXPIRY_SECONDS,
        download_filename: Optional[str] = None,
    ) -> str:
        """Generates a time-limited pre-signed GET URL for web and mobile clients."""
        params: Dict[str, Any] = {
            "Bucket": self.bucket_name,
            "Key": object_key,
        }
        if download_filename:
            safe_name = download_filename.replace('"', "").replace("\n", "").replace("\r", "")
            params["ResponseContentDisposition"] = f'inline; filename="{safe_name}"'

        try:
            return self.public_client.generate_presigned_url(
                ClientMethod="get_object",
                Params=params,
                ExpiresIn=expires_in,
                HttpMethod="GET",
            )
        except Exception as exc:
            raise MediaStorageError(
                f"Failed to generate pre-signed download URL: {exc}",
                status_code=503,
            ) from exc

    def delete_object(self, object_key: str) -> None:
        """Best-effort deletion of a single object from MinIO."""
        try:
            self.client.delete_object(Bucket=self.bucket_name, Key=object_key)
        except Exception as exc:
            logger.warning("Failed to delete MinIO object '%s': %s", object_key, exc)

    def delete_attachment_objects(
        self,
        file_path: str,
        thumbnail_path: Optional[str] = None,
    ) -> None:
        """Deletes both primary media object and its thumbnail (if present)."""
        self.delete_object(file_path)
        if thumbnail_path:
            self.delete_object(thumbnail_path)


_storage_service_singleton: Optional[StorageService] = None


def get_storage_service() -> StorageService:
    """FastAPI dependency returning the shared StorageService instance."""
    global _storage_service_singleton
    if _storage_service_singleton is None:
        _storage_service_singleton = StorageService()
    return _storage_service_singleton
