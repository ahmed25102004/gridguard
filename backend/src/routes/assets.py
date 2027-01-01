from typing import Annotated, Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..middleware.rbac import log_access_denied
from ..models.asset import Asset
from ..models.user import User
from ..schemas.asset import (
    AssetCreate,
    AssetListResponse,
    AssetManualLinkRequest,
    AssetResponse,
    AssetStatusUpdateRequest,
    AssetSummaryResponse,
    AssetUpdate,
    LocationResponse,
    SpatialRadiusFilter,
)
from ..services.asset_service import AssetService
from ..services.audit_service import extract_client_ip, record_audit_event
from ..services.permission_service import PermissionService

router = APIRouter(
    prefix="/assets",
    tags=["Grid Asset Inventory"],
)


def _asset_snapshot(asset: Asset) -> Dict[str, Any]:
    return {
        "asset_id": asset.asset_id,
        "name": asset.name,
        "asset_type": asset.asset_type,
        "manufacturer": asset.manufacturer,
        "status": asset.status,
        "health_score": asset.health_score,
        "capacity_kva": asset.capacity_kva,
        "voltage_rating_kv": asset.voltage_rating_kv,
        "substation_id": asset.substation_id,
    }


def _get_user_substation_scope(user: User) -> Optional[int]:
    """
    Extracts regional substation boundary from user permissions/role.
    Admin users have global visibility (None); localized operators are scoped to their assigned substation.
    """
    # If the user has Admin or SuperAdmin role, they have global visibility
    if user.role and user.role.name in ["Admin", "SuperAdmin"]:
        return None

    # For operators and technicians, enforce isolation if user is linked to specific substation
    # If the user has a substation attribute or is scoped, return it; otherwise default to unrestricted or check user
    if hasattr(user, "substation_id") and getattr(user, "substation_id") is not None:
        return getattr(user, "substation_id")

    return None


def _get_technician_asset_scope(user: User) -> Optional[int]:
    """
    Technicians without a fixed substation_id are scoped exclusively to assets
    referenced by Work Orders assigned to them.
    """
    role_name = getattr(user.role, "name", None)
    if role_name == "Technician" and getattr(user, "substation_id", None) is None:
        return user.id
    return None


def _require_asset_write_role(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    """Restrict asset creation/updates to users holding assets:write or substations:write."""
    if not PermissionService.user_has_any_permission(
        db, current_user, ("assets:write", "substations:write")
    ):
        role_name = getattr(getattr(current_user, "role", None), "name", None)
        log_access_denied(
            db,
            current_user,
            request,
            f"RBAC: role '{role_name}' lacks assets:write permission",
            substation_id=getattr(current_user, "substation_id", None),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Modifying electrical assets requires Engineer or Admin privileges.",
        )
    return current_user


def _require_asset_status_role(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    """Strictly authorize operational asset status transitions via assets:status."""
    if not PermissionService.user_has_any_permission(
        db, current_user, ("assets:status",)
    ):
        role_name = getattr(getattr(current_user, "role", None), "name", None)
        log_access_denied(
            db,
            current_user,
            request,
            f"RBAC: role '{role_name}' lacks assets:status permission",
            substation_id=getattr(current_user, "substation_id", None),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Changing electrical asset status requires 'assets:status' permission.",
        )
    return current_user


def _require_asset_delete_role(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    """Strictly restrict destructive asset deletion to users with assets:delete."""
    if not PermissionService.user_has_any_permission(
        db, current_user, ("assets:delete",)
    ):
        role_name = getattr(getattr(current_user, "role", None), "name", None)
        log_access_denied(
            db,
            current_user,
            request,
            f"RBAC: role '{role_name}' lacks assets:delete permission",
            substation_id=getattr(current_user, "substation_id", None),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: Deleting assets is restricted to Administrators.",
        )
    return current_user


@router.post(
    "",
    response_model=AssetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new electrical grid asset",
)
def create_asset(
    asset_in: AssetCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_asset_write_role),
):
    """
    Creates a new electrical asset (Transformer, Switch, Cable, Meter, Pole).
    Enforces tenant/substation isolation to prevent cross-region asset assignment.
    """
    scope = _get_user_substation_scope(current_user)
    asset = AssetService.create_asset(db, asset_in, scoped_substation_id=scope)
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="ASSET_CREATE",
        asset_id=asset.id,
        substation_id=asset.substation_id,
        ip_address=extract_client_ip(request),
        after_values=_asset_snapshot(asset),
        details=f"Created asset {asset.asset_id} ({asset.name})",
    )
    return asset


@router.get(
    "",
    response_model=AssetListResponse,
    status_code=status.HTTP_200_OK,
    summary="List electrical assets with pagination and filters",
)
def list_assets(
    page: int = Query(1, ge=1, description="Page number"),
    limit: int = Query(50, ge=1, le=500, description="Items per page (supports 500+ records)"),
    search: Optional[str] = Query(None, description="Debounced search query (Asset ID, Name, Manufacturer)"),
    status: Optional[str] = Query(None, description="Filter by status (Active, Maintenance, Fault)"),
    asset_type: Optional[str] = Query(None, description="Filter by asset type"),
    substation_id: Optional[int] = Query(None, description="Filter by specific substation ID"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retrieves paginated grid assets with debounced search and multi-criteria filters.
    Optimized for smooth rendering of 500+ records in the Next.js asset data table.
    """
    scope = _get_user_substation_scope(current_user)
    tech_asset_scope = _get_technician_asset_scope(current_user)
    skip = (page - 1) * limit
    items, total = AssetService.list_assets(
        db=db,
        skip=skip,
        limit=limit,
        search=search,
        status_filter=status,
        asset_type=asset_type,
        substation_id=substation_id,
        scoped_substation_id=scope,
        technician_user_id=tech_asset_scope,
    )
    return AssetListResponse(
        total=total,
        page=page,
        limit=limit,
        items=items,
    )


@router.get(
    "/summary",
    response_model=AssetSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Aggregate asset status KPI summary",
)
def get_assets_summary(
    substation_id: Optional[int] = Query(None, description="Filter by specific substation ID"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Returns exact DB-aggregated asset counts per operational status within user scope."""
    return AssetService.get_asset_summary(
        db=db,
        substation_id=substation_id,
        scoped_substation_id=_get_user_substation_scope(current_user),
        technician_user_id=_get_technician_asset_scope(current_user),
    )


@router.get(
    "/spatial/radius",
    status_code=status.HTTP_200_OK,
    summary="PostGIS spatial radius query for assets within designated zone",
)
def get_assets_in_radius(
    lat: float = Query(..., ge=-90.0, le=90.0, description="Center latitude"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Center longitude"),
    radius_km: float = Query(5.0, gt=0.0, le=500.0, description="Radius in kilometers"),
    asset_type: Optional[str] = Query(None, description="Filter by asset type"),
    substation_id: Optional[int] = Query(None, description="Filter by substation"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Spatial PostGIS query retrieving all electrical assets located within a designated zone radius.
    Calculates geographic distance and sorts results by proximity.
    """
    scope = _get_user_substation_scope(current_user)
    results = AssetService.find_assets_within_radius(
        db=db,
        center_lat=lat,
        center_lon=lon,
        radius_km=radius_km,
        asset_type=asset_type,
        substation_id=substation_id,
        scoped_substation_id=scope,
        technician_user_id=_get_technician_asset_scope(current_user),
    )

    return [
        {
            "asset": AssetResponse.model_validate(asset),
            "distance_km": dist_km,
        }
        for asset, dist_km in results
    ]


@router.get(
    "/{id}",
    response_model=AssetResponse,
    status_code=status.HTTP_200_OK,
    summary="Get single electrical asset by ID",
)
def get_asset(
    id: Annotated[int, Path(ge=1, le=2147483647)],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieves full specification, status, and spatial coordinates of an asset."""
    scope = _get_user_substation_scope(current_user)
    tech_asset_scope = _get_technician_asset_scope(current_user)
    asset = AssetService.get_asset_by_id(
        db,
        id,
        scoped_substation_id=scope,
        technician_user_id=tech_asset_scope,
    )
    return asset


@router.put(
    "/{id}",
    response_model=AssetResponse,
    status_code=status.HTTP_200_OK,
    summary="Update electrical asset details",
)
def update_asset(
    id: Annotated[int, Path(ge=1, le=2147483647)],
    asset_in: AssetUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_asset_write_role),
):
    """Updates operational state, capacity ratings, or spatial location of an asset."""
    scope = _get_user_substation_scope(current_user)
    existing = AssetService.get_asset_by_id(db, id, scoped_substation_id=scope)
    if asset_in.status is not None and asset_in.status.value != existing.status:
        if not PermissionService.user_has_any_permission(
            db, current_user, ("assets:status",)
        ):
            role_name = getattr(getattr(current_user, "role", None), "name", None)
            log_access_denied(
                db,
                current_user,
                request,
                f"RBAC: role '{role_name}' attempted asset status change without 'assets:status'",
                asset_id=existing.id,
                substation_id=existing.substation_id,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access forbidden: Changing asset status requires 'assets:status' permission.",
            )
    before_snap = _asset_snapshot(existing)
    asset = AssetService.update_asset(db, id, asset_in, scoped_substation_id=scope)
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="ASSET_UPDATE",
        asset_id=asset.id,
        substation_id=asset.substation_id,
        ip_address=extract_client_ip(request),
        before_values=before_snap,
        after_values=_asset_snapshot(asset),
        details=f"Updated asset {asset.asset_id}",
    )
    return asset


@router.patch(
    "/{id}/status",
    response_model=AssetResponse,
    status_code=status.HTTP_200_OK,
    summary="Update operational status of an electrical asset",
)
def update_asset_status(
    id: Annotated[int, Path(ge=1, le=2147483647)],
    payload: AssetStatusUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_asset_status_role),
):
    """Strictly authorized operational status transition within user substation scope."""
    scope = _get_user_substation_scope(current_user)
    existing = AssetService.get_asset_by_id(db, id, scoped_substation_id=scope)
    before_snap = _asset_snapshot(existing)
    asset = AssetService.update_asset(
        db,
        id,
        AssetUpdate(status=payload.status),
        scoped_substation_id=scope,
    )
    reason_suffix = f" ({payload.reason.strip()})" if payload.reason and payload.reason.strip() else ""
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="ASSET_STATUS_UPDATE",
        asset_id=asset.id,
        substation_id=asset.substation_id,
        ip_address=extract_client_ip(request),
        before_values=before_snap,
        after_values=_asset_snapshot(asset),
        details=f"Changed status of asset {asset.asset_id} from {before_snap['status']} to {asset.status}{reason_suffix}",
    )
    return asset


@router.put(
    "/{id}/link-manual",
    response_model=AssetResponse,
    status_code=status.HTTP_200_OK,
    summary="Link or Unlink an Indexed OEM Manual to an Asset",
)
def link_asset_manual(
    id: Annotated[int, Path(ge=1, le=2147483647)],
    payload: AssetManualLinkRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_asset_write_role),
):
    """Explicitly links a substation asset to an indexed OEM manual_id (or null to unlink)."""
    scope = _get_user_substation_scope(current_user)
    asset = AssetService.get_asset_by_id(db, id, scoped_substation_id=scope)
    prev_manual = getattr(asset, "linked_manual_id", None)
    clean_mid = payload.manual_id.strip() if payload.manual_id and payload.manual_id.strip() else None
    asset.linked_manual_id = clean_mid
    db.commit()
    db.refresh(asset)
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="ASSET_LINK_MANUAL",
        asset_id=asset.id,
        substation_id=asset.substation_id,
        ip_address=extract_client_ip(request),
        before_values={"linked_manual_id": prev_manual},
        after_values={"linked_manual_id": clean_mid},
        details=f"Linked asset {asset.asset_id} to manual '{clean_mid}'",
    )
    return asset


@router.delete(
    "/{id}",
    status_code=status.HTTP_200_OK,
    summary="Delete electrical asset record",
)
def delete_asset(
    id: Annotated[int, Path(ge=1, le=2147483647)],
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_asset_delete_role),
):
    """Removes asset record while validating regional security clearance."""
    scope = _get_user_substation_scope(current_user)
    existing = AssetService.get_asset_by_id(db, id, scoped_substation_id=scope)
    before_snap = _asset_snapshot(existing)
    sub_id = existing.substation_id
    asset_code = existing.asset_id
    AssetService.delete_asset(db, id, scoped_substation_id=scope)
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="ASSET_DELETE",
        asset_id=None,
        substation_id=sub_id,
        ip_address=extract_client_ip(request),
        before_values=before_snap,
        details=f"Deleted asset {asset_code} (id={id})",
    )
    return {"message": f"Asset with ID {id} successfully deleted."}
