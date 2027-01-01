from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from sqlalchemy.orm import Session

from ..database import get_db
from ..helpers.auth import get_current_user
from ..middleware.rbac import log_access_denied
from ..models.user import User
from ..models.work_order import WorkOrder
from ..schemas.work_order import (
    OutageCause,
    WorkOrderAssign,
    WorkOrderCreate,
    WorkOrderPriority,
    WorkOrderResponse,
    WorkOrderStatus,
    WorkOrderStatusUpdate,
    WorkOrderWithDispatchResponse,
)
from ..services.audit_service import extract_client_ip, record_audit_event
from ..services.permission_service import PermissionService
from ..services.work_order_service import WorkOrderService
from .assets import _get_user_substation_scope

router = APIRouter(prefix="/work-orders", tags=["Work Orders"])


def _wo_snapshot(wo: WorkOrder) -> Dict[str, Any]:
    return {
        "title": wo.title,
        "status": wo.status,
        "priority": wo.priority,
        "equipment_id": wo.equipment_id,
        "asset_id": wo.asset_id,
        "substation_id": wo.substation_id,
        "assigned_to_id": wo.assigned_to_id,
        "resolution_notes": wo.resolution_notes,
    }


def _get_technician_scope(user: User) -> Optional[int]:
    """Technicians may only view and execute work orders assigned to themselves."""
    role_name = getattr(user.role, "name", None)
    return user.id if role_name == "Technician" else None


def require_roles(allowed_roles: List[str]):
    """
    Role/permission authorization dependency for Work Order mutations.
    Honors granular DB permissions (`work_orders:write`) alongside built-in roles.
    """
    def role_checker(
        request: Request,
        db: Session = Depends(get_db),
        current_user: User = Depends(get_current_user),
    ) -> User:
        if PermissionService.user_has_any_permission(
            db, current_user, ("work_orders:write",)
        ):
            return current_user
        user_role_name = getattr(current_user.role, "name", None)
        log_access_denied(
            db,
            current_user,
            request,
            f"RBAC: role '{user_role_name}' lacks work_orders:write permission",
            substation_id=getattr(current_user, "substation_id", None),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Access forbidden: requires 'work_orders:write' permission "
                f"(roles: {allowed_roles}). Current user role: '{user_role_name}'."
            ),
        )

    return role_checker


def _require_work_order_status_access(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    """Require work_orders:write or work_orders:execute for status updates."""
    if not PermissionService.user_has_any_permission(
        db, current_user, ("work_orders:write", "work_orders:execute")
    ):
        user_role_name = getattr(current_user.role, "name", None)
        log_access_denied(
            db,
            current_user,
            request,
            f"RBAC: role '{user_role_name}' lacks work_orders:write/execute permission",
            substation_id=getattr(current_user, "substation_id", None),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: updating work order status requires 'work_orders:write' or 'work_orders:execute'.",
        )
    return current_user


@router.post(
    "",
    response_model=WorkOrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new Work Order",
    description="Creates a work order in initial 'Pending' state. Restricted to Engineers and Admins.",
)
def create_work_order(
    payload: WorkOrderCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    wo = WorkOrderService.create_work_order(
        db=db,
        payload=payload,
        creator=current_user,
        scoped_substation_id=_get_user_substation_scope(current_user),
    )
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="WORK_ORDER_CREATE",
        asset_id=wo.asset_id,
        substation_id=wo.substation_id,
        work_order_id=wo.id,
        ip_address=extract_client_ip(request),
        after_values=_wo_snapshot(wo),
        details=f"Created work order #{wo.id}: {wo.title}",
    )
    return wo


@router.get(
    "",
    response_model=List[WorkOrderResponse],
    summary="List Work Orders",
    description="Retrieves a list of work orders with optional filtering by status, priority, outage cause, or substation.",
)
def list_work_orders(
    status: Optional[WorkOrderStatus] = Query(None, description="Filter by state machine status"),
    priority: Optional[WorkOrderPriority] = Query(None, description="Filter by priority level"),
    outage_cause: Optional[OutageCause] = Query(None, description="Filter by outage root cause"),
    substation_id: Optional[int] = Query(None, description="Filter by substation ID"),
    assigned_to_id: Optional[int] = Query(None, description="Filter by assigned technician user ID"),
    equipment_id: Optional[str] = Query(None, description="Filter by equipment asset code (e.g. AST-TRF-001)"),
    skip: int = Query(0, ge=0, description="Pagination offset"),
    limit: int = Query(100, ge=1, le=500, description="Pagination page size"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WorkOrderService.list_work_orders(
        db=db,
        status_filter=status.value if status else None,
        priority_filter=priority.value if priority else None,
        outage_cause_filter=outage_cause.value if outage_cause else None,
        substation_id=substation_id,
        assigned_to_id=assigned_to_id,
        equipment_id=equipment_id,
        skip=skip,
        limit=limit,
        scoped_substation_id=_get_user_substation_scope(current_user),
        assignee_only_user_id=_get_technician_scope(current_user),
    )


@router.get(
    "/{work_order_id}",
    response_model=WorkOrderResponse,
    summary="Get Work Order Details",
    description="Fetches full details of a single work order by its unique ID.",
)
def get_work_order(
    work_order_id: Annotated[int, Path(ge=1, le=2147483647)],
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return WorkOrderService.get_work_order_by_id(
        db=db,
        work_order_id=work_order_id,
        scoped_substation_id=_get_user_substation_scope(current_user),
        assignee_only_user_id=_get_technician_scope(current_user),
    )


@router.post(
    "/{work_order_id}/assign",
    response_model=WorkOrderWithDispatchResponse,
    summary="Assign Technician & Trigger Mobile Dispatch",
    description="Assigns a qualified technician to the work order, updates status to 'Assigned', and dispatches a mobile notification. Restricted to Engineers and Admins.",
)
def assign_technician(
    work_order_id: int,
    payload: WorkOrderAssign,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["Admin", "Engineer"])),
):
    scope = _get_user_substation_scope(current_user)
    before_wo = _wo_snapshot(
        WorkOrderService.get_work_order_by_id(
            db=db, work_order_id=work_order_id, scoped_substation_id=scope
        )
    )
    work_order, notification = WorkOrderService.assign_technician(
        db=db,
        work_order_id=work_order_id,
        payload=payload,
        assigner=current_user,
        scoped_substation_id=scope,
    )
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="WORK_ORDER_ASSIGN",
        asset_id=work_order.asset_id,
        substation_id=work_order.substation_id,
        work_order_id=work_order.id,
        ip_address=extract_client_ip(request),
        before_values=before_wo,
        after_values=_wo_snapshot(work_order),
        details=f"Assigned work order #{work_order.id} to user #{payload.technician_id}",
    )
    return WorkOrderWithDispatchResponse(
        work_order=WorkOrderResponse.model_validate(work_order),
        dispatch_notification=notification,
    )


@router.put(
    "/{work_order_id}/status",
    response_model=WorkOrderResponse,
    summary="Update Work Order Status (State Machine)",
    description="Executes a strictly validated status transition in the state machine (e.g., Assigned -> In Progress -> Completed -> Verified). Invalid jumps return HTTP 422.",
)
def update_status(
    work_order_id: int,
    payload: WorkOrderStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(_require_work_order_status_access),
):
    scope = _get_user_substation_scope(current_user)
    tech_scope = _get_technician_scope(current_user)
    before_wo = _wo_snapshot(
        WorkOrderService.get_work_order_by_id(
            db=db,
            work_order_id=work_order_id,
            scoped_substation_id=scope,
            assignee_only_user_id=tech_scope,
        )
    )
    wo = WorkOrderService.update_status(
        db=db,
        work_order_id=work_order_id,
        payload=payload,
        updater=current_user,
        scoped_substation_id=scope,
        assignee_only_user_id=tech_scope,
    )
    record_audit_event(
        db,
        user_id=current_user.id,
        action_type="WORK_ORDER_STATUS_UPDATE",
        asset_id=wo.asset_id,
        substation_id=wo.substation_id,
        work_order_id=wo.id,
        ip_address=extract_client_ip(request),
        before_values=before_wo,
        after_values=_wo_snapshot(wo),
        details=f"Transitioned work order #{wo.id} to {wo.status}",
    )
    return wo
