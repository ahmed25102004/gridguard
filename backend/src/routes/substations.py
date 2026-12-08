from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..models.asset import Asset
from ..models.substation import Feeder, Substation
from ..models.user import User
from ..models.work_order import WorkOrder
from ..schemas.substation import (
    FeederSummary,
    SubstationDetailResponse,
    SubstationResponse,
)
from .assets import _get_user_substation_scope

router = APIRouter(
    prefix="/substations",
    tags=["Substations"],
)


@router.get(
    "",
    response_model=List[SubstationResponse],
    status_code=status.HTTP_200_OK,
    summary="List Permitted Substations",
)
def list_substations(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[SubstationResponse]:
    """Return substations accessible to the authenticated user respecting tenant scope."""
    scope = _get_user_substation_scope(current_user)
    query = db.query(Substation)
    if scope is not None:
        query = query.filter(Substation.id == scope)
    elif getattr(current_user.role, "name", None) == "Technician":
        assigned_sub_ids = [
            row[0]
            for row in db.query(WorkOrder.substation_id)
            .filter(
                WorkOrder.assigned_to_id == current_user.id,
                WorkOrder.substation_id.isnot(None),
            )
            .distinct()
            .all()
        ]
        query = query.filter(Substation.id.in_(assigned_sub_ids)) if assigned_sub_ids else query.filter(Substation.id == -1)
    substations = query.order_by(Substation.id.asc()).all()

    asset_counts = dict(
        db.query(Asset.substation_id, func.count(Asset.id))
        .group_by(Asset.substation_id)
        .all()
    )
    feeder_counts = dict(
        db.query(Feeder.substation_id, func.count(Feeder.id))
        .group_by(Feeder.substation_id)
        .all()
    )

    return [
        SubstationResponse(
            id=sub.id,
            name=sub.name,
            code=sub.code,
            location=sub.location,
            voltage_level_kv=sub.voltage_level_kv,
            status=sub.status,
            created_by_id=sub.created_by_id,
            asset_count=int(asset_counts.get(sub.id, 0)),
            feeder_count=int(feeder_counts.get(sub.id, 0)),
            created_at=sub.created_at,
            updated_at=sub.updated_at,
        )
        for sub in substations
    ]


@router.get(
    "/{substation_id}",
    response_model=SubstationDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Substation Details",
)
def get_substation_detail(
    substation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SubstationDetailResponse:
    scope = _get_user_substation_scope(current_user)
    if scope is not None and substation_id != scope:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tenant violation: Access to substations outside assigned zone is denied.",
        )
    if scope is None and getattr(current_user.role, "name", None) == "Technician":
        has_assigned_sub = (
            db.query(WorkOrder.id)
            .filter(
                WorkOrder.assigned_to_id == current_user.id,
                WorkOrder.substation_id == substation_id,
            )
            .first()
        )
        if not has_assigned_sub:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access forbidden: Technicians may only view substations of assigned work orders.",
            )

    sub = db.query(Substation).filter(Substation.id == substation_id).first()
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Substation with ID {substation_id} not found.",
        )

    asset_count = (
        db.query(func.count(Asset.id))
        .filter(Asset.substation_id == sub.id)
        .scalar()
        or 0
    )
    feeders = (
        db.query(Feeder)
        .filter(Feeder.substation_id == sub.id)
        .order_by(Feeder.id.asc())
        .all()
    )

    return SubstationDetailResponse(
        id=sub.id,
        name=sub.name,
        code=sub.code,
        location=sub.location,
        voltage_level_kv=sub.voltage_level_kv,
        status=sub.status,
        created_by_id=sub.created_by_id,
        asset_count=int(asset_count),
        feeder_count=len(feeders),
        created_at=sub.created_at,
        updated_at=sub.updated_at,
        feeders=[FeederSummary.model_validate(f) for f in feeders],
    )
