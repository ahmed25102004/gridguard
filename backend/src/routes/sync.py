from __future__ import annotations

import gzip
from typing import Callable, List, Optional
import zlib

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.user import User
from ..schemas.sync import (
    SyncLogEntryResponse,
    SyncPullRequest,
    SyncPullResponse,
    SyncPushRequest,
    SyncPushResponse,
)
from ..services.sync_service import SyncService

# Maximum decompressed sync burst payload size (10 MB) guarding against zip-bomb DoS
MAX_DECOMPRESSED_SYNC_BYTES = 10 * 1024 * 1024


class GzipDecompressingRoute(APIRoute):
    """
    Custom FastAPI APIRoute supporting incoming `Content-Encoding: gzip` request bodies
    from mobile clients on constrained cellular links, with strict size bounds.
    """

    def get_route_handler(self) -> Callable:
        original_route_handler = super().get_route_handler()

        async def custom_route_handler(request: Request) -> Response:
            content_encoding = (request.headers.get("content-encoding") or "").lower()
            if "gzip" in content_encoding:
                compressed_body = await request.body()
                decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
                try:
                    raw = decompressor.decompress(
                        compressed_body, MAX_DECOMPRESSED_SYNC_BYTES + 1
                    )
                    if decompressor.unconsumed_tail or len(raw) > MAX_DECOMPRESSED_SYNC_BYTES:
                        return JSONResponse(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            content={
                                "detail": "Decompressed Gzip sync payload exceeds 10 MB limit."
                            },
                        )
                    raw += decompressor.flush()
                    if len(raw) > MAX_DECOMPRESSED_SYNC_BYTES:
                        return JSONResponse(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            content={
                                "detail": "Decompressed Gzip sync payload exceeds 10 MB limit."
                            },
                        )
                except (zlib.error, gzip.BadGzipFile, EOFError):
                    return JSONResponse(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        content={"detail": "Malformed Gzip request payload."},
                    )

                request._body = raw  # noqa: SLF001 - standard Starlette body cache override
                request.state.gzip_request = True
            else:
                accept_enc = (request.headers.get("accept-encoding") or "").lower()
                request.state.gzip_request = "gzip" in accept_enc

            return await original_route_handler(request)

        return custom_route_handler


router = APIRouter(
    prefix="/sync",
    tags=["Offline-First Mobile Sync Engine"],
    route_class=GzipDecompressingRoute,
)


@router.post(
    "/pull",
    response_model=SyncPullResponse,
    status_code=status.HTTP_200_OK,
    summary="Fetch Delta Server Changes Since Last Sync Timestamp",
)
def sync_pull_delta(
    payload: SyncPullRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SyncPullResponse:
    compressed = bool(getattr(request.state, "gzip_request", False))
    return SyncService.pull_delta(
        db=db,
        user=current_user,
        req=payload,
        payload_compressed=compressed,
    )


@router.post(
    "/push",
    response_model=SyncPushResponse,
    status_code=status.HTTP_200_OK,
    summary="Commit Offline Mobile Mutations with Idempotency & Conflict Resolution",
)
def sync_push_mutations(
    payload: SyncPushRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SyncPushResponse:
    compressed = bool(getattr(request.state, "gzip_request", False))
    return SyncService.push_mutations(
        db=db,
        user=current_user,
        req=payload,
        payload_compressed=compressed,
    )


@router.get(
    "/logs",
    response_model=List[SyncLogEntryResponse],
    status_code=status.HTTP_200_OK,
    summary="List Recent Offline Sync Sessions & Conflict Logs",
)
def get_sync_logs(
    device_id: Optional[str] = Query(default=None, max_length=128),
    limit: int = Query(default=30, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[SyncLogEntryResponse]:
    return SyncService.list_sync_logs(
        db=db,
        user=current_user,
        device_id=device_id,
        limit=limit,
    )
