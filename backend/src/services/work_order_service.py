import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set

from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from ..models.asset import Asset, AssetStatus
from ..models.substation import Substation
from ..models.user import User
from ..models.work_order import WorkOrder
from ..schemas.work_order import (
    DispatchNotification,
    OutageCause,
    WorkOrderAssign,
    WorkOrderCreate,
    WorkOrderStatus,
    WorkOrderStatusUpdate,
)

logger = logging.getLogger("gridguard.work_orders")

# Strict State Machine Transition Graph
ALLOWED_TRANSITIONS: Dict[str, Set[str]] = {
    WorkOrderStatus.PENDING.value: {WorkOrderStatus.ASSIGNED.value},
    WorkOrderStatus.ASSIGNED.value: {
        WorkOrderStatus.IN_PROGRESS.value,
        WorkOrderStatus.PENDING.value,
    },
    WorkOrderStatus.IN_PROGRESS.value: {
        WorkOrderStatus.ASSIGNED.value,
        WorkOrderStatus.COMPLETED.value,
    },
    WorkOrderStatus.COMPLETED.value: {WorkOrderStatus.VERIFIED.value},
    WorkOrderStatus.VERIFIED.value: set(),  # Terminal state
}


class WorkOrderService:
    """
    Manages Work Order business logic, state machine validation,
    atomic database mutations, and technician dispatch notification triggers.
    """

    @staticmethod
    def validate_transition(current_status: str, target_status: str) -> None:
        """
        Enforces strict state machine jumps:
        Pending -> Assigned -> In Progress -> Completed -> Verified.
        Rejects invalid transitions with HTTP 422.
        """
        if current_status == target_status:
            return

        allowed = ALLOWED_TRANSITIONS.get(current_status, set())
        if target_status not in allowed:
            allowed_str = ", ".join(f"'{s}'" for s in sorted(allowed)) or "None (Terminal State)"
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Invalid status transition from '{current_status}' to '{target_status}'. "
                    f"Allowed transitions from '{current_status}': [{allowed_str}]."
                ),
            )

    @classmethod
    def _resolve_and_validate_assignee(
        cls,
        db: Session,
        technician_id: int,
        target_substation_id: Optional[int],
    ) -> User:
        """Validates assignee existence, active status, role eligibility, and substation scope."""
        technician = db.query(User).filter(User.id == technician_id).first()
        if not technician:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Technician with User ID {technician_id} does not exist.",
            )
        if not technician.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot assign work order to an inactive technician account.",
            )
        tech_role = getattr(technician.role, "name", None)
        if tech_role not in {"Technician", "Engineer"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"User #{technician_id} has role '{tech_role}'; only Technicians or Engineers can be assigned work orders.",
            )
        tech_substation = getattr(technician, "substation_id", None)
        if (
            tech_substation is not None
            and target_substation_id is not None
            and tech_substation != target_substation_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Tenant violation: Operator #{technician_id} is scoped to substation "
                    f"#{tech_substation} and cannot be assigned to substation #{target_substation_id}."
                ),
            )
        return technician

    @classmethod
    def create_work_order(
        cls,
        db: Session,
        payload: WorkOrderCreate,
        creator: User,
        scoped_substation_id: Optional[int] = None,
    ) -> WorkOrder:
        """
        Atomically creates a new Work Order (in 'Pending' or directly 'Assigned' if
        assigned_to_id is provided) while respecting substation isolation.
        """
        matched_asset: Optional[Asset] = None
        if payload.equipment_id:
            matched_asset = (
                db.query(Asset)
                .filter(Asset.asset_id == payload.equipment_id)
                .execution_options(skip_tenant_scope=True)
                .first()
            )
            if (
                matched_asset
                and scoped_substation_id is not None
                and matched_asset.substation_id != scoped_substation_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Tenant violation: Cannot create work orders for assets outside your assigned substation.",
                )

        target_substation_id = (
            payload.substation_id
            if payload.substation_id is not None
            else (matched_asset.substation_id if matched_asset else scoped_substation_id)
        )

        if (
            scoped_substation_id is not None
            and target_substation_id is not None
            and target_substation_id != scoped_substation_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tenant violation: Cannot create work orders outside your assigned substation.",
            )

        # Validate substation existence if provided
        if target_substation_id is not None:
            substation = db.query(Substation).filter(Substation.id == target_substation_id).first()
            if not substation:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Substation with ID {target_substation_id} does not exist. Use a valid substation ID or set it to null.",
                )

        initial_status = WorkOrderStatus.PENDING.value
        assignee_id: Optional[int] = None
        if payload.assigned_to_id is not None:
            assignee = cls._resolve_and_validate_assignee(
                db, payload.assigned_to_id, target_substation_id
            )
            assignee_id = assignee.id
            initial_status = WorkOrderStatus.ASSIGNED.value

        work_order = WorkOrder(
            title=payload.title,
            description=payload.description,
            substation_id=target_substation_id,
            equipment_id=payload.equipment_id,
            asset_id=matched_asset.id if matched_asset else None,
            priority=payload.priority.value,
            status=initial_status,
            outage_cause=payload.outage_cause.value if payload.outage_cause else None,
            affected_customers_count=payload.affected_customers_count,
            scheduled_date=payload.scheduled_date,
            assigned_to_id=assignee_id,
            created_by_id=creator.id,
            version_id=1,
        )

        try:
            db.add(work_order)
            db.commit()
            db.refresh(work_order)
            logger.info("Created WorkOrder #%d (%s) by User #%d", work_order.id, work_order.title, creator.id)
            return work_order
        except Exception as e:
            db.rollback()
            logger.error("Failed to create work order: %s", str(e))
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database transaction failed while creating work order.",
            )

    @classmethod
    def get_work_order_by_id(
        cls,
        db: Session,
        work_order_id: int,
        scoped_substation_id: Optional[int] = None,
        assignee_only_user_id: Optional[int] = None,
    ) -> WorkOrder:
        """Retrieves a single work order enforcing tenant and technician assignment scope."""
        work_order = db.query(WorkOrder).filter(WorkOrder.id == work_order_id).first()
        if not work_order:
            if scoped_substation_id is not None:
                exists_other = (
                    db.query(WorkOrder.id)
                    .filter(WorkOrder.id == work_order_id)
                    .execution_options(skip_tenant_scope=True)
                    .first()
                )
                if exists_other is not None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Tenant violation: Access to work orders outside your assigned substation is denied.",
                    )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Work Order with ID {work_order_id} does not exist.",
            )
        if (
            scoped_substation_id is not None
            and work_order.substation_id != scoped_substation_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tenant violation: Access to work orders outside your assigned substation is denied.",
            )
        if (
            assignee_only_user_id is not None
            and work_order.assigned_to_id != assignee_only_user_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access forbidden: Technicians may only access work orders assigned to them.",
            )
        return work_order

    @classmethod
    def list_work_orders(
        cls,
        db: Session,
        status_filter: Optional[str] = None,
        priority_filter: Optional[str] = None,
        outage_cause_filter: Optional[str] = None,
        substation_id: Optional[int] = None,
        assigned_to_id: Optional[int] = None,
        equipment_id: Optional[str] = None,
        skip: int = 0,
        limit: int = 100,
        scoped_substation_id: Optional[int] = None,
        assignee_only_user_id: Optional[int] = None,
    ) -> List[WorkOrder]:
        """Queries work orders enforcing substation scoping and Technician assignment isolation."""
        query = db.query(WorkOrder)

        if scoped_substation_id is not None:
            if substation_id is not None and substation_id != scoped_substation_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Tenant violation: Access to work orders outside your assigned substation is denied.",
                )
            query = query.filter(WorkOrder.substation_id == scoped_substation_id)
        elif substation_id:
            query = query.filter(WorkOrder.substation_id == substation_id)

        if assignee_only_user_id is not None:
            query = query.filter(WorkOrder.assigned_to_id == assignee_only_user_id)
        elif assigned_to_id:
            query = query.filter(WorkOrder.assigned_to_id == assigned_to_id)

        if status_filter:
            query = query.filter(WorkOrder.status == status_filter)
        if priority_filter:
            query = query.filter(WorkOrder.priority == priority_filter)
        if outage_cause_filter:
            query = query.filter(WorkOrder.outage_cause == outage_cause_filter)
        if equipment_id:
            query = query.filter(WorkOrder.equipment_id == equipment_id)

        return query.order_by(WorkOrder.created_at.desc()).offset(skip).limit(limit).all()

    @classmethod
    def assign_technician(
        cls,
        db: Session,
        work_order_id: int,
        payload: WorkOrderAssign,
        assigner: User,
        scoped_substation_id: Optional[int] = None,
    ) -> tuple[WorkOrder, DispatchNotification]:
        """
        Assigns work order to a technician, transitions status to 'Assigned',
        and triggers mobile dispatch notification.
        """
        work_order = cls.get_work_order_by_id(
            db, work_order_id, scoped_substation_id=scoped_substation_id
        )

        # Work orders in Completed or Verified state cannot be re-assigned
        if work_order.status in [WorkOrderStatus.COMPLETED.value, WorkOrderStatus.VERIFIED.value]:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot assign work order in '{work_order.status}' status.",
            )

        # Validate technician eligibility & substation boundary
        technician = cls._resolve_and_validate_assignee(
            db, payload.technician_id, work_order.substation_id
        )

        # State transition: if Pending, transition to Assigned
        if work_order.status == WorkOrderStatus.PENDING.value:
            cls.validate_transition(work_order.status, WorkOrderStatus.ASSIGNED.value)
            work_order.status = WorkOrderStatus.ASSIGNED.value

        work_order.assigned_to_id = technician.id

        try:
            db.commit()
            db.refresh(work_order)
        except StaleDataError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Concurrent modification conflict detected. Please reload work order.",
            )
        except Exception as e:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to assign technician: {str(e)}",
            )

        # Dispatch notification payload trigger (Mobile Technician Hub)
        notification = DispatchNotification(
            work_order_id=work_order.id,
            technician_id=technician.id,
            technician_email=technician.email,
            title=work_order.title,
            priority=work_order.priority,
            status=work_order.status,
            dispatched_at=datetime.now(timezone.utc),
        )

        logger.info(
            "DISPATCH ENGINE: Sent mobile notification for WorkOrder #%d to Technician %s (ID: %d)",
            work_order.id,
            technician.email,
            technician.id,
        )

        return work_order, notification

    @classmethod
    def update_status(
        cls,
        db: Session,
        work_order_id: int,
        payload: WorkOrderStatusUpdate,
        updater: User,
        scoped_substation_id: Optional[int] = None,
        assignee_only_user_id: Optional[int] = None,
    ) -> WorkOrder:
        """
        Updates work order status strictly adhering to state machine transitions,
        role boundaries, and execution notes persistence.
        """
        work_order = cls.get_work_order_by_id(
            db,
            work_order_id,
            scoped_substation_id=scoped_substation_id,
            assignee_only_user_id=assignee_only_user_id,
        )
        target_status = payload.status.value
        updater_role = getattr(updater.role, "name", "")

        # Enforce State Machine validation
        cls.validate_transition(work_order.status, target_status)

        if (
            updater_role == "Technician"
            and work_order.status == WorkOrderStatus.ASSIGNED.value
            and target_status == WorkOrderStatus.PENDING.value
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Engineers and Admins can unassign or return a work order to Pending.",
            )

        # Business rules for specific target states & Asset lifecycle handoff
        now_utc = datetime.now(timezone.utc)
        linked_asset: Optional[Asset] = work_order.asset
        if linked_asset is None and work_order.equipment_id:
            linked_asset = (
                db.query(Asset).filter(Asset.asset_id == work_order.equipment_id).first()
            )
            if linked_asset is not None:
                work_order.asset_id = linked_asset.id

        if target_status == WorkOrderStatus.IN_PROGRESS.value:
            if not work_order.assigned_to_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Cannot move work order to 'In Progress' without an assigned technician.",
                )
            if linked_asset is not None and linked_asset.status == AssetStatus.ACTIVE.value:
                linked_asset.status = AssetStatus.MAINTENANCE.value

        elif target_status == WorkOrderStatus.COMPLETED.value:
            work_order.completed_at = now_utc
            if linked_asset is not None:
                linked_asset.last_inspection_date = now_utc

        elif target_status == WorkOrderStatus.VERIFIED.value:
            # Only Engineers or Admins can verify
            if updater_role not in ["Admin", "Engineer"]:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only Engineers and Admins are authorized to verify and close work orders.",
                )
            work_order.verified_at = now_utc
            if linked_asset is not None:
                linked_asset.last_inspection_date = now_utc
                if payload.restore_asset_active and linked_asset.status in (
                    AssetStatus.MAINTENANCE.value,
                    AssetStatus.FAULT.value,
                ):
                    linked_asset.status = AssetStatus.ACTIVE.value

        clean_note = (payload.resolution_notes or "").strip()
        if clean_note:
            if work_order.resolution_notes and clean_note not in work_order.resolution_notes:
                work_order.resolution_notes = (
                    f"{work_order.resolution_notes}\n[{target_status}] {clean_note}"
                )
            else:
                work_order.resolution_notes = clean_note

        work_order.status = target_status

        try:
            db.commit()
            db.refresh(work_order)
            logger.info("WorkOrder #%d transitioned to '%s' by User #%d", work_order.id, target_status, updater.id)
            return work_order
        except StaleDataError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Concurrent modification conflict detected. Please reload work order.",
            )
        except Exception as e:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to update work order status: {str(e)}",
            )
