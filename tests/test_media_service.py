import hashlib
import io
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlencode

import pytest
from botocore.exceptions import ClientError
from fastapi import status
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Disable SpatiaLite DDL triggers in SQLite for in-memory testing
import geoalchemy2.admin.dialects.sqlite as sqlite_admin

sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.src.database import Base, get_db
from backend.src.helpers.auth import create_access_token, hash_password
from backend.src.main import app
from backend.src.models import (
    AuditLog,
    MediaAttachment,
    Permission,
    Role,
    Substation,
    User,
    WorkOrder,
)
from backend.src.services.storage_service import (
    MAX_FILE_SIZE_BYTES,
    PRESIGNED_UPLOAD_EXPIRY_SECONDS,
    MediaIntegrityError,
    MediaNotFoundError,
    MediaSizeExceededError,
    MediaValidationError,
    StorageService,
    detect_mime_from_bytes,
    generate_image_thumbnail,
    get_storage_service,
)

# Isolated in-memory SQLite database for tests
test_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(test_engine, "connect")
def setup_sqlite_spatial_functions(dbapi_connection, connection_record):
    dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
    dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
    dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)


TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


class InMemoryS3Client:
    """
    Lightweight S3/MinIO fake client implementing the subset of boto3 S3 APIs
    used by StorageService for deterministic offline testing.
    """

    def __init__(self, endpoint_url: str = "http://localhost:9000") -> None:
        self.endpoint_url = endpoint_url.rstrip("/")
        self.buckets: set[str] = set()
        self.objects: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.presigned_calls: list[Dict[str, Any]] = []

    @staticmethod
    def _client_error(code: str, message: str) -> ClientError:
        return ClientError({"Error": {"Code": code, "Message": message}}, "s3_op")

    def head_bucket(self, Bucket: str) -> Dict[str, Any]:
        if Bucket not in self.buckets:
            raise self._client_error("404", f"Bucket {Bucket} does not exist")
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def create_bucket(self, Bucket: str) -> Dict[str, Any]:
        self.buckets.add(Bucket)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def put_object(
        self,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str = "application/octet-stream",
        ContentLength: Optional[int] = None,
    ) -> Dict[str, Any]:
        self.buckets.add(Bucket)
        self.objects[(Bucket, Key)] = {
            "Body": Body,
            "ContentType": ContentType,
            "ContentLength": ContentLength if ContentLength is not None else len(Body),
        }
        return {"ETag": hashlib.md5(Body).hexdigest()}

    def head_object(self, Bucket: str, Key: str) -> Dict[str, Any]:
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise self._client_error("404", f"Key {Key} not found")
        return {
            "ContentLength": item["ContentLength"],
            "ContentType": item["ContentType"],
        }

    def get_object(self, Bucket: str, Key: str) -> Dict[str, Any]:
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise self._client_error("NoSuchKey", f"Key {Key} not found")
        return {
            "Body": io.BytesIO(item["Body"]),
            "ContentLength": item["ContentLength"],
            "ContentType": item["ContentType"],
        }

    def delete_object(self, Bucket: str, Key: str) -> Dict[str, Any]:
        self.objects.pop((Bucket, Key), None)
        return {"ResponseMetadata": {"HTTPStatusCode": 204}}

    def generate_presigned_url(
        self,
        ClientMethod: str,
        Params: Dict[str, Any],
        ExpiresIn: int = 900,
        HttpMethod: Optional[str] = None,
    ) -> str:
        bucket = Params["Bucket"]
        key = Params["Key"]
        query: Dict[str, Any] = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Expires": ExpiresIn,
            "method": HttpMethod or ClientMethod,
        }
        if "ContentType" in Params:
            query["ContentType"] = Params["ContentType"]
        if "ContentLength" in Params:
            query["ContentLength"] = Params["ContentLength"]
        if "ResponseContentDisposition" in Params:
            query["response-content-disposition"] = Params["ResponseContentDisposition"]

        self.presigned_calls.append(
            {
                "client_method": ClientMethod,
                "params": dict(Params),
                "expires_in": ExpiresIn,
                "http_method": HttpMethod,
            }
        )
        return f"{self.endpoint_url}/{bucket}/{key}?{urlencode(query)}"


def _make_sample_jpeg(width: int = 800, height: int = 600) -> bytes:
    img = Image.new("RGB", (width, height), color=(24, 92, 168))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _make_sample_png_rgba(width: int = 640, height: int = 480) -> bytes:
    img = Image.new("RGBA", (width, height), color=(15, 160, 110, 180))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_sample_pdf() -> bytes:
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


@pytest.fixture(autouse=True)
def mock_redis_blacklist(monkeypatch):
    monkeypatch.setattr("backend.src.helpers.auth.is_token_blacklisted", lambda token: False)


@pytest.fixture(scope="function")
def fake_s3() -> InMemoryS3Client:
    return InMemoryS3Client(endpoint_url="http://localhost:9000")


@pytest.fixture(scope="function")
def storage_service(fake_s3: InMemoryS3Client) -> StorageService:
    return StorageService(
        endpoint_url="http://localhost:9000",
        public_endpoint_url="http://localhost:9000",
        bucket_name="gridguard-inspections",
        s3_client=fake_s3,
        public_s3_client=fake_s3,
    )


@pytest.fixture(scope="function")
def db_session():
    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()

    perm = Permission(name="work_orders:all", description="Manage work orders")
    role_admin = Role(name="Admin", description="Admin", permissions=[perm])
    role_engineer = Role(name="Engineer", description="Engineer", permissions=[perm])
    role_tech = Role(name="Technician", description="Technician", permissions=[perm])
    db.add_all([perm, role_admin, role_engineer, role_tech])
    db.commit()

    sub1 = Substation(
        id=1,
        name="Cairo North Primary",
        code="SUB-CAI-01",
        location="30.0444, 31.2357",
        voltage_level_kv=220.0,
        status="OPERATIONAL",
    )
    sub2 = Substation(
        id=2,
        name="Alexandria West Terminal",
        code="SUB-ALX-02",
        location="31.2001, 29.9187",
        voltage_level_kv=132.0,
        status="OPERATIONAL",
    )
    db.add_all([sub1, sub2])
    db.commit()

    admin_user = User(
        email="admin@gridguard.io",
        hashed_password=hash_password("AdminPass123!"),
        full_name="Admin User",
        role_id=role_admin.id,
        is_active=True,
    )
    engineer_sub1 = User(
        email="eng1@gridguard.io",
        hashed_password=hash_password("EngPass123!"),
        full_name="Engineer Sub1",
        role_id=role_engineer.id,
        substation_id=sub1.id,
        is_active=True,
    )
    tech_sub1 = User(
        email="tech1@gridguard.io",
        hashed_password=hash_password("TechPass123!"),
        full_name="Technician Sub1",
        role_id=role_tech.id,
        substation_id=sub1.id,
        is_active=True,
    )
    tech_sub2 = User(
        email="tech2@gridguard.io",
        hashed_password=hash_password("TechPass123!"),
        full_name="Technician Sub2",
        role_id=role_tech.id,
        substation_id=sub2.id,
        is_active=True,
    )
    tech_unscoped = User(
        email="tech-unscoped@gridguard.io",
        hashed_password=hash_password("TechPass123!"),
        full_name="Technician Unscoped",
        role_id=role_tech.id,
        substation_id=None,
        is_active=True,
    )
    db.add_all([admin_user, engineer_sub1, tech_sub1, tech_sub2, tech_unscoped])
    db.commit()

    wo_sub1 = WorkOrder(
        title="Inspect Transformer T1 Bushings",
        substation_id=sub1.id,
        status="In Progress",
        priority="High",
        assigned_to_id=tech_sub1.id,
        created_by_id=admin_user.id,
    )
    wo_sub2 = WorkOrder(
        title="SF6 Breaker Pressure Audit",
        substation_id=sub2.id,
        status="Assigned",
        priority="Medium",
        assigned_to_id=tech_sub2.id,
        created_by_id=admin_user.id,
    )
    wo_unscoped_assigned = WorkOrder(
        title="Emergency Relay Check",
        substation_id=sub2.id,
        status="Assigned",
        priority="Emergency",
        assigned_to_id=tech_unscoped.id,
        created_by_id=admin_user.id,
    )
    db.add_all([wo_sub1, wo_sub2, wo_unscoped_assigned])
    db.commit()

    try:
        yield {
            "db": db,
            "admin": admin_user,
            "engineer_sub1": engineer_sub1,
            "tech_sub1": tech_sub1,
            "tech_sub2": tech_sub2,
            "tech_unscoped": tech_unscoped,
            "wo_sub1": wo_sub1,
            "wo_sub2": wo_sub2,
            "wo_unscoped_assigned": wo_unscoped_assigned,
        }
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)


@pytest.fixture(scope="function")
def client(db_session, storage_service: StorageService):
    db = db_session["db"]

    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage_service] = lambda: storage_service
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _auth_headers(user: User) -> Dict[str, str]:
    token = create_access_token(data={"sub": user.email, "role": user.role.name})
    return {"Authorization": f"Bearer {token}"}


# =============================================================================
# 1. Unit Tests — StorageService, Magic Bytes & Pillow Thumbnails
# =============================================================================


def test_detect_mime_from_bytes():
    assert detect_mime_from_bytes(_make_sample_jpeg()) == "image/jpeg"
    assert detect_mime_from_bytes(_make_sample_png_rgba()) == "image/png"
    assert detect_mime_from_bytes(_make_sample_pdf()) == "application/pdf"
    assert detect_mime_from_bytes(b"#!/bin/bash\nrm -rf /\n") is None
    assert detect_mime_from_bytes(b"tiny") is None


def test_generate_image_thumbnail_resizes_and_flattens_rgba():
    png_bytes = _make_sample_png_rgba(1200, 900)
    thumb_bytes = generate_image_thumbnail(png_bytes, max_size=(320, 320))
    assert detect_mime_from_bytes(thumb_bytes) == "image/jpeg"

    with Image.open(io.BytesIO(thumb_bytes)) as thumb_img:
        assert thumb_img.mode == "RGB"
        assert thumb_img.width <= 320
        assert thumb_img.height <= 320


def test_generate_image_thumbnail_rejects_corrupted_bytes():
    with pytest.raises(MediaValidationError):
        generate_image_thumbnail(b"\xff\xd8\xffcorrupted-not-valid-jpeg")


def test_storage_service_presigned_upload_and_bucket_autocreate(
    storage_service: StorageService, fake_s3: InMemoryS3Client
):
    assert "gridguard-inspections" not in fake_s3.buckets

    res = storage_service.generate_presigned_upload_url(
        work_order_id=42,
        filename="bushing_thermal.jpg",
        content_type="image/jpeg",
        file_size=2048,
    )

    assert "gridguard-inspections" in fake_s3.buckets
    assert res["expires_in"] == PRESIGNED_UPLOAD_EXPIRY_SECONDS == 900
    assert res["file_path"].startswith("work-orders/42/")
    assert res["file_path"].endswith(".jpg")
    assert res["required_headers"]["Content-Type"] == "image/jpeg"
    assert "X-Amz-Expires=900" in res["upload_url"]
    assert fake_s3.presigned_calls[-1]["http_method"] == "PUT"


def test_storage_service_rejects_invalid_mime_and_oversized_file(
    storage_service: StorageService,
):
    with pytest.raises(MediaValidationError) as mime_exc:
        storage_service.generate_presigned_upload_url(
            work_order_id=1,
            filename="script.sh",
            content_type="text/x-shellscript",
            file_size=128,
        )
    assert mime_exc.value.status_code == 415

    with pytest.raises(MediaSizeExceededError) as size_exc:
        storage_service.generate_presigned_upload_url(
            work_order_id=1,
            filename="huge.jpg",
            content_type="image/jpeg",
            file_size=MAX_FILE_SIZE_BYTES + 1,
        )
    assert size_exc.value.status_code == 413


def test_verify_uploaded_object_deletes_spoofed_mime_and_oversized(
    storage_service: StorageService, fake_s3: InMemoryS3Client
):
    storage_service.ensure_bucket()

    # Spoofed MIME: declared JPEG, actual bytes are plain text
    spoof_key = storage_service.build_object_key(1, "deadbeef1234", "image/jpeg")
    fake_s3.put_object(
        Bucket="gridguard-inspections",
        Key=spoof_key,
        Body=b"this is actually plain text pretending to be jpeg",
        ContentType="image/jpeg",
    )
    with pytest.raises(MediaValidationError):
        storage_service.verify_and_process_uploaded_object(
            work_order_id=1,
            file_id="deadbeef1234",
            file_path=spoof_key,
            declared_content_type="image/jpeg",
        )
    assert ("gridguard-inspections", spoof_key) not in fake_s3.objects

    # Oversized object in storage (> 10MB)
    big_key = storage_service.build_object_key(1, "beefcafe5678", "application/pdf")
    fake_s3.put_object(
        Bucket="gridguard-inspections",
        Key=big_key,
        Body=b"%PDF-1.4\n" + b"0" * (MAX_FILE_SIZE_BYTES + 100),
        ContentType="application/pdf",
    )
    with pytest.raises(MediaSizeExceededError):
        storage_service.verify_and_process_uploaded_object(
            work_order_id=1,
            file_id="beefcafe5678",
            file_path=big_key,
            declared_content_type="application/pdf",
        )
    assert ("gridguard-inspections", big_key) not in fake_s3.objects


def test_verify_uploaded_object_missing_and_sha256_mismatch(
    storage_service: StorageService, fake_s3: InMemoryS3Client
):
    storage_service.ensure_bucket()
    missing_key = storage_service.build_object_key(1, "missing00001", "image/png")
    with pytest.raises(MediaNotFoundError):
        storage_service.verify_and_process_uploaded_object(
            work_order_id=1,
            file_id="missing00001",
            file_path=missing_key,
            declared_content_type="image/png",
        )

    pdf_bytes = _make_sample_pdf()
    pdf_key = storage_service.build_object_key(1, "pdfcheck0001", "application/pdf")
    fake_s3.put_object(
        Bucket="gridguard-inspections",
        Key=pdf_key,
        Body=pdf_bytes,
        ContentType="application/pdf",
    )
    with pytest.raises(MediaIntegrityError):
        storage_service.verify_and_process_uploaded_object(
            work_order_id=1,
            file_id="pdfcheck0001",
            file_path=pdf_key,
            declared_content_type="application/pdf",
            expected_sha256="0" * 64,
        )


# =============================================================================
# 2. End-to-End FastAPI Media Endpoints & Substation RBAC Tests
# =============================================================================


def test_full_jpeg_presigned_upload_link_thumbnail_and_download_flow(
    client: TestClient, db_session, fake_s3: InMemoryS3Client
):
    tech1 = db_session["tech_sub1"]
    wo1 = db_session["wo_sub1"]
    db = db_session["db"]

    jpeg_bytes = _make_sample_jpeg(1024, 768)
    expected_sha = hashlib.sha256(jpeg_bytes).hexdigest()

    # Step 1: Technician in Substation 1 requests pre-signed PUT URL
    presign_resp = client.post(
        "/media/presigned-upload",
        headers=_auth_headers(tech1),
        json={
            "work_order_id": wo1.id,
            "filename": "bushing_inspection.jpg",
            "content_type": "image/jpeg",
            "file_size": len(jpeg_bytes),
        },
    )
    assert presign_resp.status_code == status.HTTP_200_OK
    presign_data = presign_resp.json()
    assert presign_data["expires_in"] == 900
    assert presign_data["content_type"] == "image/jpeg"
    assert presign_data["upload_url"].startswith("http://localhost:9000/gridguard-inspections/")

    # Simulate direct client HTTP PUT to MinIO using the issued object key
    fake_s3.put_object(
        Bucket="gridguard-inspections",
        Key=presign_data["file_path"],
        Body=jpeg_bytes,
        ContentType="image/jpeg",
    )

    # Step 2: Link uploaded object to WorkOrder
    link_resp = client.post(
        f"/work-orders/{wo1.id}/attachments",
        headers=_auth_headers(tech1),
        json={
            "file_id": presign_data["file_id"],
            "file_path": presign_data["file_path"],
            "original_filename": "bushing_inspection.jpg",
            "content_type": "image/jpeg",
            "expected_sha256": expected_sha,
            "description": "HV bushing thermal hotspot check",
        },
    )
    assert link_resp.status_code == status.HTTP_201_CREATED
    att = link_resp.json()
    assert att["file_id"] == presign_data["file_id"]
    assert att["work_order_id"] == wo1.id
    assert att["file_size"] == len(jpeg_bytes)
    assert att["sha256_checksum"] == expected_sha
    assert att["thumbnail_path"] == f"thumbnails/{wo1.id}/{presign_data['file_id']}.jpg"
    assert att["download_url"] is not None
    assert att["thumbnail_url"] is not None

    # Verify Pillow thumbnail was actually written to MinIO
    assert ("gridguard-inspections", att["thumbnail_path"]) in fake_s3.objects

    # Verify DB record + audit event
    db_record = (
        db.query(MediaAttachment)
        .filter(MediaAttachment.file_id == presign_data["file_id"])
        .first()
    )
    assert db_record is not None
    assert db_record.sha256_checksum == expected_sha

    audit_entry = (
        db.query(AuditLog)
        .filter(AuditLog.action_type == "WORK_ORDER_ATTACHMENT_ADD")
        .first()
    )
    assert audit_entry is not None
    assert audit_entry.work_order_id == wo1.id

    # Step 3: Duplicate link returns 409 Conflict
    dup_resp = client.post(
        f"/work-orders/{wo1.id}/attachments",
        headers=_auth_headers(tech1),
        json={
            "file_id": presign_data["file_id"],
            "file_path": presign_data["file_path"],
            "original_filename": "bushing_inspection.jpg",
            "content_type": "image/jpeg",
        },
    )
    assert dup_resp.status_code == status.HTTP_409_CONFLICT

    # Step 4: List attachments & fetch on-demand pre-signed GET download URL
    list_resp = client.get(
        f"/work-orders/{wo1.id}/attachments",
        headers=_auth_headers(tech1),
    )
    assert list_resp.status_code == status.HTTP_200_OK
    assert list_resp.json()["total"] == 1

    dl_resp = client.get(
        f"/media/{presign_data['file_id']}/download-url?expires_in=600",
        headers=_auth_headers(tech1),
    )
    assert dl_resp.status_code == status.HTTP_200_OK
    dl_data = dl_resp.json()
    assert dl_data["expires_in"] == 600
    assert dl_data["thumbnail_url"] is not None
    assert "X-Amz-Expires=600" in dl_data["download_url"]


def test_pdf_attachment_has_no_thumbnail_and_records_checksum(
    client: TestClient, db_session, fake_s3: InMemoryS3Client
):
    eng1 = db_session["engineer_sub1"]
    wo1 = db_session["wo_sub1"]
    pdf_bytes = _make_sample_pdf()

    presign_resp = client.post(
        "/media/presigned-upload",
        headers=_auth_headers(eng1),
        json={
            "work_order_id": wo1.id,
            "filename": "dga_oil_lab_report.pdf",
            "content_type": "application/pdf",
            "file_size": len(pdf_bytes),
        },
    )
    assert presign_resp.status_code == status.HTTP_200_OK
    p = presign_resp.json()

    fake_s3.put_object(
        Bucket="gridguard-inspections",
        Key=p["file_path"],
        Body=pdf_bytes,
        ContentType="application/pdf",
    )

    link_resp = client.post(
        f"/work-orders/{wo1.id}/attachments",
        headers=_auth_headers(eng1),
        json={
            "file_id": p["file_id"],
            "file_path": p["file_path"],
            "original_filename": "dga_oil_lab_report.pdf",
            "content_type": "application/pdf",
        },
    )
    assert link_resp.status_code == status.HTTP_201_CREATED
    body = link_resp.json()
    assert body["content_type"] == "application/pdf"
    assert body["thumbnail_path"] is None
    assert body["thumbnail_url"] is None
    assert body["sha256_checksum"] == hashlib.sha256(pdf_bytes).hexdigest()


def test_technician_substation_isolation_enforced(
    client: TestClient, db_session, fake_s3: InMemoryS3Client
):
    tech1 = db_session["tech_sub1"]
    tech2 = db_session["tech_sub2"]
    tech_unscoped = db_session["tech_unscoped"]
    wo1 = db_session["wo_sub1"]
    wo2 = db_session["wo_sub2"]
    wo_unscoped = db_session["wo_unscoped_assigned"]

    # Technician 1 (Substation 1) CANNOT request upload URL for WorkOrder in Substation 2
    forbidden_presign = client.post(
        "/media/presigned-upload",
        headers=_auth_headers(tech1),
        json={
            "work_order_id": wo2.id,
            "filename": "photo.jpg",
            "content_type": "image/jpeg",
            "file_size": 1024,
        },
    )
    assert forbidden_presign.status_code == status.HTTP_403_FORBIDDEN

    # Technician 1 CANNOT link attachment to WorkOrder in Substation 2
    forbidden_link = client.post(
        f"/work-orders/{wo2.id}/attachments",
        headers=_auth_headers(tech1),
        json={
            "file_id": "abcd1234efgh",
            "file_path": f"work-orders/{wo2.id}/abcd1234efgh.jpg",
            "original_filename": "photo.jpg",
            "content_type": "image/jpeg",
        },
    )
    assert forbidden_link.status_code == status.HTTP_403_FORBIDDEN

    # Technician 2 uploads to their own Substation 2 work order -> succeeds
    png_bytes = _make_sample_png_rgba()
    p2 = client.post(
        "/media/presigned-upload",
        headers=_auth_headers(tech2),
        json={
            "work_order_id": wo2.id,
            "filename": "breaker_gauge.png",
            "content_type": "image/png",
            "file_size": len(png_bytes),
        },
    ).json()
    fake_s3.put_object(
        Bucket="gridguard-inspections",
        Key=p2["file_path"],
        Body=png_bytes,
        ContentType="image/png",
    )
    link2 = client.post(
        f"/work-orders/{wo2.id}/attachments",
        headers=_auth_headers(tech2),
        json={
            "file_id": p2["file_id"],
            "file_path": p2["file_path"],
            "original_filename": "breaker_gauge.png",
            "content_type": "image/png",
        },
    )
    assert link2.status_code == status.HTTP_201_CREATED

    # Technician 1 CANNOT list or download Technician 2's Substation 2 attachment
    assert (
        client.get(f"/work-orders/{wo2.id}/attachments", headers=_auth_headers(tech1)).status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        client.get(f"/media/{p2['file_id']}/download-url", headers=_auth_headers(tech1)).status_code
        == status.HTTP_403_FORBIDDEN
    )

    # Unscoped Technician fallback: allowed on assigned WO, forbidden on unassigned WO
    assert (
        client.post(
            "/media/presigned-upload",
            headers=_auth_headers(tech_unscoped),
            json={
                "work_order_id": wo_unscoped.id,
                "filename": "relay.jpg",
                "content_type": "image/jpeg",
                "file_size": 1024,
            },
        ).status_code
        == status.HTTP_200_OK
    )
    assert (
        client.post(
            "/media/presigned-upload",
            headers=_auth_headers(tech_unscoped),
            json={
                "work_order_id": wo1.id,
                "filename": "relay.jpg",
                "content_type": "image/jpeg",
                "file_size": 1024,
            },
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )


def test_strict_mime_and_10mb_schema_enforcement(client: TestClient, db_session):
    admin = db_session["admin"]
    wo1 = db_session["wo_sub1"]

    # Disallowed MIME type
    bad_mime = client.post(
        "/media/presigned-upload",
        headers=_auth_headers(admin),
        json={
            "work_order_id": wo1.id,
            "filename": "malware.exe",
            "content_type": "application/octet-stream",
            "file_size": 512,
        },
    )
    assert bad_mime.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    # Over 10MB cap
    too_big = client.post(
        "/media/presigned-upload",
        headers=_auth_headers(admin),
        json={
            "work_order_id": wo1.id,
            "filename": "huge_scan.pdf",
            "content_type": "application/pdf",
            "file_size": MAX_FILE_SIZE_BYTES + 1,
        },
    )
    assert too_big.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_delete_attachment_cleans_up_storage_and_enforces_owner_rule(
    client: TestClient, db_session, fake_s3: InMemoryS3Client
):
    admin = db_session["admin"]
    tech1 = db_session["tech_sub1"]
    wo1 = db_session["wo_sub1"]
    db = db_session["db"]

    jpeg_bytes = _make_sample_jpeg()
    p = client.post(
        "/media/presigned-upload",
        headers=_auth_headers(admin),
        json={
            "work_order_id": wo1.id,
            "filename": "admin_photo.jpg",
            "content_type": "image/jpeg",
            "file_size": len(jpeg_bytes),
        },
    ).json()
    fake_s3.put_object(
        Bucket="gridguard-inspections",
        Key=p["file_path"],
        Body=jpeg_bytes,
        ContentType="image/jpeg",
    )
    att = client.post(
        f"/work-orders/{wo1.id}/attachments",
        headers=_auth_headers(admin),
        json={
            "file_id": p["file_id"],
            "file_path": p["file_path"],
            "original_filename": "admin_photo.jpg",
            "content_type": "image/jpeg",
        },
    ).json()

    # Technician in same substation cannot delete an attachment uploaded by Admin
    tech_del = client.delete(
        f"/work-orders/{wo1.id}/attachments/{att['file_id']}",
        headers=_auth_headers(tech1),
    )
    assert tech_del.status_code == status.HTTP_403_FORBIDDEN

    # Admin deletes attachment -> removes DB record + MinIO object + thumbnail + logs audit
    admin_del = client.delete(
        f"/work-orders/{wo1.id}/attachments/{att['file_id']}",
        headers=_auth_headers(admin),
    )
    assert admin_del.status_code == status.HTTP_204_NO_CONTENT
    assert ("gridguard-inspections", att["file_path"]) not in fake_s3.objects
    assert ("gridguard-inspections", att["thumbnail_path"]) not in fake_s3.objects
    assert (
        db.query(MediaAttachment)
        .filter(MediaAttachment.file_id == att["file_id"])
        .first()
        is None
    )
    assert (
        db.query(AuditLog)
        .filter(AuditLog.action_type == "WORK_ORDER_ATTACHMENT_DELETE")
        .first()
        is not None
    )
