from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from ..models.alert import Alert, AlertStatus
from ..models.asset import Asset
from ..models.location import Location
from ..models.sync_log import (
    ConflictStrategy,
    FieldWorkLog,
    SyncDirection,
    SyncLog,
    SyncMutationLedger,
)
from ..models.user import User
from ..models.work_order import WorkOrder
from ..schemas.sync import (
    ConflictRecord,
    MutationResultItem,
    SyncAlertItem,
    SyncAssetItem,
    SyncLogEntryResponse,
    SyncMutationItem,
    SyncPullRequest,
    SyncPullResponse,
    SyncPushRequest,
    SyncPushResponse,
    SyncWorkLogItem,
    SyncWorkOrderItem,
)

# Guard against misconfigured mobile clocks drifting far into the future
MAX_CLOCK_SKEW_SECONDS = 300
PROTECTED_WORK_ORDER_STATES = {"Verified", "Cancelled"}
PROTECTED_ASSET_STATES = {"Decommissioned"}
# SQLite only supports a single writer and fails immediately on concurrent SHARED->RESERVED upgrades
_SQLITE_SYNC_WRITE_LOCK = threading.RLock()


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize naive SQLite or aware PostgreSQL datetimes into UTC-aware datetimes."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _wo_to_dict(wo: WorkOrder) -> Dict[str, Any]:
    return {
        "id": wo.id,
        "work_order_number": wo.work_order_number,
        "title": wo.title,
        "description": wo.description,
        "resolution_notes": wo.resolution_notes,
        "substation_id": wo.substation_id,
        "equipment_id": wo.equipment_id,
        "asset_id": wo.asset_id,
        "status": wo.status,
        "priority": wo.priority,
        "outage_cause": wo.outage_cause,
        "affected_customers_count": wo.affected_customers_count,
        "assigned_to_id": wo.assigned_to_id,
        "created_by_id": wo.created_by_id,
        "version_id": wo.version_id,
        "updated_at": (_to_utc(wo.updated_at) or datetime.now(timezone.utc)).isoformat(),
    }


def _asset_to_dict(asset: Asset) -> Dict[str, Any]:
    return {
        "id": asset.id,
        "asset_id": asset.asset_id,
        "name": asset.name,
        "asset_type": asset.asset_type,
        "manufacturer": asset.manufacturer,
        "status": asset.status,
        "health_score": asset.health_score,
        "substation_id": asset.substation_id,
        "latitude": asset.location.latitude if asset.location else None,
        "longitude": asset.location.longitude if asset.location else None,
        "last_inspection_date": (
            _to_utc(asset.last_inspection_date).isoformat()
            if asset.last_inspection_date
            else None
        ),
        "updated_at": (_to_utc(asset.updated_at) or datetime.now(timezone.utc)).isoformat(),
    }


class SyncService:
    """
    Bidirectional Offline-First Delta Synchronization Engine.

    Features:
      - Delta pull (`POST /api/v1/sync/pull`) with tenant/technician scoping and cursor pagination
      - Strictly idempotent delta push (`POST /api/v1/sync/push`) backed by `SyncMutationLedger`
      - Dual conflict resolution: Last-Write-Wins (LWW) + Server-Timestamp-Wins + Hybrid policy
      - Full session & conflict tracking in `SyncLog`
    """

    @staticmethod
    def _resolve_scopes(user: User, requested_substation_id: Optional[int]) -> Tuple[Optional[int], Optional[int]]:
        role_name = getattr(user.role, "name", None)
        user_sub = getattr(user, "substation_id", None)

        if role_name == "Admin" or role_name == "SuperAdmin":
            effective_substation = requested_substation_id
        else:
            if user_sub is not None:
                if requested_substation_id is not None and requested_substation_id != user_sub:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Tenant violation: cannot sync data outside assigned substation.",
                    )
                effective_substation = user_sub
            else:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: account has no assigned substation.",
                )

        technician_id = user.id if role_name == "Technician" else None
        return effective_substation, technician_id

    @staticmethod
    def pull_delta(
        db: Session,
        user: User,
        req: SyncPullRequest,
        *,
        payload_compressed: bool = False,
    ) -> SyncPullResponse:
        t0 = time.perf_counter()
        server_now = datetime.now(timezone.utc)
        since_utc = _to_utc(req.last_sync_timestamp)
        effective_sub, tech_id = SyncService._resolve_scopes(user, req.substation_id)
        wanted = set(req.entity_types)

        # Collect matching records per requested entity type, then apply cursor + limit slice
        tagged_records: List[Tuple[str, Any]] = []

        if "work_order" in wanted:
            wo_stmt = select(WorkOrder).order_by(WorkOrder.updated_at.asc(), WorkOrder.id.asc())
            if effective_sub is not None:
                wo_stmt = wo_stmt.where(
                    or_(WorkOrder.substation_id == effective_sub, WorkOrder.substation_id.is_(None))
                )
            if tech_id is not None:
                wo_stmt = wo_stmt.where(WorkOrder.assigned_to_id == tech_id)

            for wo in db.execute(wo_stmt).scalars().all():
                wo_ts = _to_utc(wo.updated_at) or server_now
                if since_utc is None or wo_ts > since_utc:
                    tagged_records.append(("work_order", wo))

        if "asset" in wanted:
            asset_stmt = (
                select(Asset)
                .options(selectinload(Asset.location))
                .order_by(Asset.updated_at.asc(), Asset.id.asc())
            )
            if effective_sub is not None:
                asset_stmt = asset_stmt.where(Asset.substation_id == effective_sub)

            for asset in db.execute(asset_stmt).scalars().all():
                a_ts = _to_utc(asset.updated_at) or server_now
                if since_utc is None or a_ts > since_utc:
                    tagged_records.append(("asset", asset))

        if "alert" in wanted:
            alert_stmt = select(Alert).order_by(Alert.updated_at.asc(), Alert.id.asc())
            if effective_sub is not None:
                alert_stmt = alert_stmt.where(
                    or_(Alert.substation_id == effective_sub, Alert.substation_id.is_(None))
                )

            for al in db.execute(alert_stmt).scalars().all():
                al_ts = _to_utc(al.updated_at) or _to_utc(al.triggered_at) or server_now
                if since_utc is None or al_ts > since_utc:
                    tagged_records.append(("alert", al))

        if "work_log" in wanted:
            wl_stmt = select(FieldWorkLog).order_by(FieldWorkLog.updated_at.asc(), FieldWorkLog.id.asc())
            if tech_id is not None:
                wl_stmt = wl_stmt.where(FieldWorkLog.technician_id == tech_id)

            for wl in db.execute(wl_stmt).scalars().all():
                wl_ts = _to_utc(wl.updated_at) or server_now
                if since_utc is None or wl_ts > since_utc:
                    tagged_records.append(("work_log", wl))

        total_matched = len(tagged_records)
        sliced = tagged_records[req.cursor : req.cursor + req.limit]
        has_more = (req.cursor + req.limit) < total_matched
        next_cursor = (req.cursor + req.limit) if has_more else None

        wo_items: List[SyncWorkOrderItem] = []
        asset_items: List[SyncAssetItem] = []
        alert_items: List[SyncAlertItem] = []
        wl_items: List[SyncWorkLogItem] = []

        for kind, obj in sliced:
            if kind == "work_order":
                wo_items.append(
                    SyncWorkOrderItem(
                        id=obj.id,
                        work_order_number=obj.work_order_number,
                        title=obj.title,
                        description=obj.description,
                        resolution_notes=obj.resolution_notes,
                        substation_id=obj.substation_id,
                        equipment_id=obj.equipment_id,
                        asset_id=obj.asset_id,
                        status=obj.status,
                        priority=obj.priority,
                        outage_cause=obj.outage_cause,
                        affected_customers_count=obj.affected_customers_count,
                        assigned_to_id=obj.assigned_to_id,
                        created_by_id=obj.created_by_id,
                        version_id=obj.version_id,
                        scheduled_date=_to_utc(obj.scheduled_date),
                        completed_at=_to_utc(obj.completed_at),
                        updated_at=_to_utc(obj.updated_at) or server_now,
                    )
                )
            elif kind == "asset":
                asset_items.append(
                    SyncAssetItem(
                        id=obj.id,
                        asset_id=obj.asset_id,
                        name=obj.name,
                        asset_type=obj.asset_type,
                        manufacturer=obj.manufacturer,
                        model_number=obj.model_number,
                        serial_number=obj.serial_number,
                        capacity_kva=obj.capacity_kva,
                        voltage_rating_kv=obj.voltage_rating_kv,
                        status=obj.status,
                        health_score=obj.health_score,
                        substation_id=obj.substation_id,
                        latitude=obj.location.latitude if obj.location else None,
                        longitude=obj.location.longitude if obj.location else None,
                        last_inspection_date=_to_utc(obj.last_inspection_date),
                        updated_at=_to_utc(obj.updated_at) or server_now,
                    )
                )
            elif kind == "alert":
                alert_items.append(
                    SyncAlertItem(
                        alert_uid=obj.alert_uid,
                        alert_id=obj.id,
                        asset_id=obj.asset_id,
                        substation_id=obj.substation_id,
                        rule_code=obj.rule_code,
                        severity=obj.severity,
                        status=obj.status,
                        acknowledged=bool(obj.acknowledged),
                        metric_name=obj.metric_name,
                        metric_value=obj.metric_value,
                        threshold=obj.threshold,
                        unit=obj.unit,
                        title=obj.title,
                        message=obj.message,
                        triggered_at=_to_utc(obj.triggered_at) or server_now,
                        updated_at=_to_utc(obj.updated_at) or server_now,
                    )
                )
            elif kind == "work_log":
                wl_items.append(
                    SyncWorkLogItem(
                        id=obj.id,
                        client_log_id=obj.client_log_id,
                        work_order_id=obj.work_order_id,
                        technician_id=obj.technician_id,
                        labor_hours=obj.labor_hours,
                        repair_actions=obj.repair_actions,
                        replaced_components=obj.replaced_components,
                        client_created_at=_to_utc(obj.client_created_at) or server_now,
                        updated_at=_to_utc(obj.updated_at) or server_now,
                    )
                )

        pulled_count = len(sliced)
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        sync_log = SyncLog(
            device_id=req.device_id,
            user_id=user.id,
            direction=SyncDirection.PULL.value,
            sync_timestamp=server_now,
            records_pulled=pulled_count,
            records_pushed=0,
            conflicts=0,
            conflict_details=None,
            strategy_used=ConflictStrategy.HYBRID.value,
            payload_compressed=payload_compressed,
            duration_ms=duration_ms,
        )
        db.add(sync_log)
        db.commit()
        db.refresh(sync_log)

        return SyncPullResponse(
            sync_log_id=sync_log.id,
            device_id=req.device_id,
            server_timestamp=server_now,
            records_pulled=pulled_count,
            has_more=has_more,
            next_cursor=next_cursor,
            work_orders=wo_items,
            assets=asset_items,
            alerts=alert_items,
            work_logs=wl_items,
        )

    @staticmethod
    def _decide_conflict(
        *,
        strategy: ConflictStrategy,
        idempotency_key: str,
        entity_type: str,
        entity_id: str,
        client_ts: datetime,
        server_ts: datetime,
        is_protected_state: bool,
        is_clock_skewed: bool,
        conflicting_fields: List[str],
        server_snapshot: Dict[str, Any],
    ) -> Tuple[str, ConflictRecord]:
        """
        Execute Last-Write-Wins (LWW) or Server-Timestamp-Wins conflict resolution
        and build an immutable ConflictRecord for SyncLog persistence.
        """
        if strategy == ConflictStrategy.SERVER_TIMESTAMP_WINS:
            winner = "SERVER"
            applied = ConflictStrategy.SERVER_TIMESTAMP_WINS.value
            reason = "Server-Timestamp-Wins policy enforced authoritative server version."
        elif strategy == ConflictStrategy.HYBRID and is_protected_state:
            winner = "SERVER"
            applied = ConflictStrategy.SERVER_TIMESTAMP_WINS.value
            reason = "Protected terminal server state (Verified/Cancelled/Decommissioned) overrides offline edit."
        elif strategy == ConflictStrategy.HYBRID and is_clock_skewed:
            winner = "SERVER"
            applied = ConflictStrategy.SERVER_TIMESTAMP_WINS.value
            reason = "Client timestamp exceeded +5m clock-skew tolerance; Server-Timestamp-Wins enforced."
        else:
            # Last-Write-Wins (LWW); exact timestamp ties resolve deterministically to SERVER
            applied = ConflictStrategy.LWW.value
            if client_ts > server_ts:
                winner = "CLIENT"
                reason = "Last-Write-Wins (LWW): newer client_timestamp superseded server version."
            else:
                winner = "SERVER"
                reason = "Last-Write-Wins (LWW): server_timestamp is newer or equal to client_timestamp."

        record = ConflictRecord(
            idempotency_key=idempotency_key,
            entity_type=entity_type,  # type: ignore[arg-type]
            entity_id=entity_id,
            strategy_applied=applied,
            winner=winner,  # type: ignore[arg-type]
            reason=reason,
            client_timestamp=client_ts,
            server_timestamp=server_ts,
            conflicting_fields=conflicting_fields,
            server_state=server_snapshot,
        )
        return winner, record

    @staticmethod
    def _load_existing_ledger(db: Session, idempotency_key: str) -> Optional[MutationResultItem]:
        existing = db.execute(
            select(SyncMutationLedger).where(
                SyncMutationLedger.idempotency_key == idempotency_key
            )
        ).scalar_one_or_none()
        if existing is None:
            return None
        cached = json.loads(existing.response_json)
        return MutationResultItem(
            idempotency_key=existing.idempotency_key,
            entity_type=existing.entity_type,  # type: ignore[arg-type]
            operation=existing.operation,  # type: ignore[arg-type]
            entity_id=str(existing.entity_ref or cached.get("entity_id") or ""),
            status="DUPLICATE_IGNORED",
            duplicate=True,
            record=cached.get("record"),
            message="Idempotent replay: mutation already committed previously.",
        )

    @staticmethod
    def push_mutations(
        db: Session,
        user: User,
        req: SyncPushRequest,
        *,
        payload_compressed: bool = False,
    ) -> SyncPushResponse:
        is_sqlite = db.bind is not None and db.bind.dialect.name == "sqlite"
        if is_sqlite:
            with _SQLITE_SYNC_WRITE_LOCK:
                return SyncService._push_mutations_impl(
                    db=db,
                    user=user,
                    req=req,
                    payload_compressed=payload_compressed,
                )
        return SyncService._push_mutations_impl(
            db=db,
            user=user,
            req=req,
            payload_compressed=payload_compressed,
        )

    @staticmethod
    def _push_mutations_impl(
        db: Session,
        user: User,
        req: SyncPushRequest,
        *,
        payload_compressed: bool = False,
    ) -> SyncPushResponse:
        t0 = time.perf_counter()
        server_now = datetime.now(timezone.utc)
        batch_watermark = _to_utc(req.last_sync_timestamp)
        effective_sub, _tech_id = SyncService._resolve_scopes(user, None)

        results: List[MutationResultItem] = []
        conflict_records: List[ConflictRecord] = []
        records_pushed = 0
        duplicates_ignored = 0
        seen_batch_keys: Dict[str, MutationResultItem] = {}

        for mut in req.mutations:
            # 1. Intra-batch duplicate idempotency check
            if mut.idempotency_key in seen_batch_keys:
                prev = seen_batch_keys[mut.idempotency_key]
                dup_item = MutationResultItem(
                    idempotency_key=mut.idempotency_key,
                    entity_type=mut.entity_type,
                    operation=mut.operation,
                    entity_id=prev.entity_id,
                    status="DUPLICATE_IGNORED",
                    duplicate=True,
                    record=prev.record,
                    message="Duplicate idempotency_key inside same push batch ignored.",
                )
                results.append(dup_item)
                duplicates_ignored += 1
                continue

            # 2. Persistent ledger idempotency check
            cached_item = SyncService._load_existing_ledger(db, mut.idempotency_key)
            if cached_item is not None:
                results.append(cached_item)
                seen_batch_keys[mut.idempotency_key] = cached_item
                duplicates_ignored += 1
                continue

            # 3. Execute mutation inside an isolated savepoint so race IntegrityErrors
            # or optimistic-lock collisions recover cleanly without aborting the burst.
            try:
                with db.begin_nested():
                    res_item, conflict_rec, was_applied = SyncService._apply_single_mutation(
                        db=db,
                        user=user,
                        device_id=req.device_id,
                        strategy=req.conflict_strategy,
                        batch_watermark=batch_watermark,
                        effective_substation=effective_sub,
                        mut=mut,
                        server_now=server_now,
                    )
                    ledger = SyncMutationLedger(
                        idempotency_key=mut.idempotency_key,
                        device_id=req.device_id,
                        user_id=user.id,
                        entity_type=mut.entity_type,
                        operation=mut.operation,
                        entity_ref=res_item.entity_id,
                        outcome=res_item.status,
                        response_json=res_item.model_dump_json(),
                        processed_at=server_now,
                    )
                    db.add(ledger)
                    db.flush()
            except IntegrityError:
                # Concurrent worker committed the same idempotency_key or unique client_log_id
                recovered = SyncService._load_existing_ledger(db, mut.idempotency_key)
                if recovered is not None:
                    results.append(recovered)
                    seen_batch_keys[mut.idempotency_key] = recovered
                    duplicates_ignored += 1
                    continue
                res_item = MutationResultItem(
                    idempotency_key=mut.idempotency_key,
                    entity_type=mut.entity_type,
                    operation=mut.operation,
                    entity_id=str(mut.entity_id or ""),
                    status="DUPLICATE_IGNORED",
                    duplicate=True,
                    message="Concurrent duplicate constraint detected; treated idempotently.",
                )
                results.append(res_item)
                seen_batch_keys[mut.idempotency_key] = res_item
                duplicates_ignored += 1
                continue
            except StaleDataError:
                # SQLAlchemy version_id_col optimistic lock tripped during concurrent write:
                # expire session state and record Server-Timestamp-Wins conflict cleanly
                db.expire_all()
                conflict_rec = ConflictRecord(
                    idempotency_key=mut.idempotency_key,
                    entity_type=mut.entity_type,
                    entity_id=str(mut.entity_id or ""),
                    strategy_applied=ConflictStrategy.SERVER_TIMESTAMP_WINS.value,
                    winner="SERVER",
                    reason="Concurrent optimistic lock version collision resolved via Server-Timestamp-Wins.",
                    client_timestamp=_to_utc(mut.client_timestamp) or server_now,
                    server_timestamp=server_now,
                    conflicting_fields=list(mut.payload.keys()),
                    server_state={},
                )
                res_item = MutationResultItem(
                    idempotency_key=mut.idempotency_key,
                    entity_type=mut.entity_type,
                    operation=mut.operation,
                    entity_id=str(mut.entity_id or ""),
                    status="CONFLICT_SERVER_WON",
                    conflict=conflict_rec,
                    message=conflict_rec.reason,
                )
                was_applied = False

            if conflict_rec is not None:
                conflict_records.append(conflict_rec)
            if was_applied:
                records_pushed += 1

            results.append(res_item)
            seen_batch_keys[mut.idempotency_key] = res_item

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        conflict_json = (
            json.dumps([c.model_dump(mode="json") for c in conflict_records])
            if conflict_records
            else None
        )

        sync_log = SyncLog(
            device_id=req.device_id,
            user_id=user.id,
            direction=SyncDirection.PUSH.value,
            sync_timestamp=server_now,
            records_pulled=0,
            records_pushed=records_pushed,
            conflicts=len(conflict_records),
            conflict_details=conflict_json,
            strategy_used=req.conflict_strategy.value,
            payload_compressed=payload_compressed,
            duration_ms=duration_ms,
        )
        db.add(sync_log)
        db.commit()
        db.refresh(sync_log)

        return SyncPushResponse(
            sync_log_id=sync_log.id,
            device_id=req.device_id,
            server_timestamp=server_now,
            strategy_used=req.conflict_strategy,
            records_pushed=records_pushed,
            duplicates_ignored=duplicates_ignored,
            conflicts=len(conflict_records),
            conflict_records=conflict_records,
            results=results,
        )

    @staticmethod
    def _apply_single_mutation(
        *,
        db: Session,
        user: User,
        device_id: str,
        strategy: ConflictStrategy,
        batch_watermark: Optional[datetime],
        effective_substation: Optional[int],
        mut: SyncMutationItem,
        server_now: datetime,
    ) -> Tuple[MutationResultItem, Optional[ConflictRecord], bool]:
        raw_client_ts = _to_utc(mut.client_timestamp) or server_now
        is_clock_skewed = raw_client_ts > (
            server_now + timedelta(seconds=MAX_CLOCK_SKEW_SECONDS)
        )
        effective_client_ts = server_now if is_clock_skewed else raw_client_ts
        base_ts = _to_utc(mut.base_updated_at) or batch_watermark
        payload = mut.payload or {}

        # --- A. WORK ORDER CREATE / UPDATE / STATUS TRANSITION ---
        if mut.entity_type == "work_order":
            if mut.operation == "create":
                wo_num = payload.get("work_order_number")
                if wo_num:
                    existing_wo = db.execute(
                        select(WorkOrder).where(WorkOrder.work_order_number == str(wo_num))
                    ).scalar_one_or_none()
                    if existing_wo is not None:
                        return (
                            MutationResultItem(
                                idempotency_key=mut.idempotency_key,
                                entity_type="work_order",
                                operation="create",
                                entity_id=str(existing_wo.id),
                                status="DUPLICATE_IGNORED",
                                duplicate=True,
                                record=_wo_to_dict(existing_wo),
                                message="Work order number already exists; ignored duplicate create.",
                            ),
                            None,
                            False,
                        )

                eq_code = payload.get("equipment_id") or payload.get("asset_code")
                linked_asset: Optional[Asset] = None
                if eq_code:
                    linked_asset = db.execute(
                        select(Asset).where(Asset.asset_id == str(eq_code))
                    ).scalar_one_or_none()

                requested_sub = payload.get("substation_id")
                asset_sub = linked_asset.substation_id if linked_asset else None
                if effective_substation is not None:
                    # Scoped user: the server decides the substation, never the client.
                    for candidate in (requested_sub, asset_sub):
                        if candidate is not None and str(candidate) != str(effective_substation):
                            return (
                                MutationResultItem(
                                    idempotency_key=mut.idempotency_key,
                                    entity_type="work_order",
                                    operation="create",
                                    entity_id="unknown",
                                    status="REJECTED",
                                    message="Substation is outside your access scope.",
                                ),
                                None,
                                False,
                            )
                    sub_id = effective_substation
                else:
                    sub_id = requested_sub or asset_sub or getattr(user, "substation_id", None)
                title = str(payload.get("title") or "Offline Field Maintenance Order").strip()
                wo = WorkOrder(
                    work_order_number=str(wo_num) if wo_num else None,
                    title=title,
                    description=payload.get("description"),
                    resolution_notes=payload.get("resolution_notes"),
                    substation_id=sub_id,
                    equipment_id=str(eq_code) if eq_code else None,
                    asset_id=linked_asset.id if linked_asset else payload.get("asset_id"),
                    status=str(payload.get("status") or "Assigned"),
                    priority=str(payload.get("priority") or "Medium"),
                    outage_cause=payload.get("outage_cause"),
                    affected_customers_count=int(payload.get("affected_customers_count") or 0),
                    assigned_to_id=payload.get("assigned_to_id", user.id),
                    created_by_id=user.id,
                    created_at=effective_client_ts,
                    updated_at=max(effective_client_ts, server_now),
                )
                db.add(wo)
                db.flush()
                return (
                    MutationResultItem(
                        idempotency_key=mut.idempotency_key,
                        entity_type="work_order",
                        operation="create",
                        entity_id=str(wo.id),
                        status="APPLIED",
                        record=_wo_to_dict(wo),
                    ),
                    None,
                    True,
                )

            # Update / Status Transition on existing WorkOrder
            target_ref = str(mut.entity_id or payload.get("id") or "").strip()
            wo_obj: Optional[WorkOrder] = None
            if target_ref.isdigit():
                wo_obj = db.execute(
                    select(WorkOrder).where(WorkOrder.id == int(target_ref))
                ).scalar_one_or_none()
            elif target_ref:
                wo_obj = db.execute(
                    select(WorkOrder).where(WorkOrder.work_order_number == target_ref)
                ).scalar_one_or_none()

            if wo_obj is not None and effective_substation is not None:
                if str(wo_obj.substation_id) != str(effective_substation):
                    wo_obj = None  # out of scope: indistinguishable from "not found"

            if wo_obj is None:
                return (
                    MutationResultItem(
                        idempotency_key=mut.idempotency_key,
                        entity_type="work_order",
                        operation=mut.operation,
                        entity_id=target_ref or "unknown",
                        status="REJECTED",
                        message=f"WorkOrder '{target_ref}' not found on server.",
                    ),
                    None,
                    False,
                )

            server_ts = _to_utc(wo_obj.updated_at) or server_now
            protected = wo_obj.status in PROTECTED_WORK_ORDER_STATES
            has_conflict = (
                protected
                or (base_ts is not None and server_ts > base_ts)
                or (base_ts is None and server_ts > raw_client_ts)
            )

            editable_fields = (
                "status",
                "resolution_notes",
                "description",
                "priority",
                "outage_cause",
                "affected_customers_count",
            )
            changed_fields = [
                f for f in editable_fields if f in payload and getattr(wo_obj, f) != payload[f]
            ]

            conflict_rec: Optional[ConflictRecord] = None
            if has_conflict and changed_fields:
                winner, conflict_rec = SyncService._decide_conflict(
                    strategy=strategy,
                    idempotency_key=mut.idempotency_key,
                    entity_type="work_order",
                    entity_id=str(wo_obj.id),
                    client_ts=raw_client_ts,
                    server_ts=server_ts,
                    is_protected_state=protected,
                    is_clock_skewed=is_clock_skewed,
                    conflicting_fields=changed_fields,
                    server_snapshot=_wo_to_dict(wo_obj),
                )
                if winner == "SERVER":
                    return (
                        MutationResultItem(
                            idempotency_key=mut.idempotency_key,
                            entity_type="work_order",
                            operation=mut.operation,
                            entity_id=str(wo_obj.id),
                            status="CONFLICT_SERVER_WON",
                            conflict=conflict_rec,
                            record=_wo_to_dict(wo_obj),
                            message=conflict_rec.reason,
                        ),
                        conflict_rec,
                        False,
                    )

            for field in editable_fields:
                if field in payload and payload[field] is not None:
                    setattr(wo_obj, field, payload[field])
            if wo_obj.status == "Completed" and wo_obj.completed_at is None:
                wo_obj.completed_at = effective_client_ts
            wo_obj.updated_at = max(effective_client_ts, server_now)
            db.flush()

            res_status = "CONFLICT_CLIENT_WON" if conflict_rec is not None else "APPLIED"
            return (
                MutationResultItem(
                    idempotency_key=mut.idempotency_key,
                    entity_type="work_order",
                    operation=mut.operation,
                    entity_id=str(wo_obj.id),
                    status=res_status,  # type: ignore[arg-type]
                    conflict=conflict_rec,
                    record=_wo_to_dict(wo_obj),
                ),
                conflict_rec,
                True,
            )

        # --- B. FIELD WORK LOG CREATE ---
        if mut.entity_type == "work_log":
            client_log_id = str(
                payload.get("client_log_id") or mut.entity_id or mut.idempotency_key
            ).strip()
            existing_log = db.execute(
                select(FieldWorkLog).where(FieldWorkLog.client_log_id == client_log_id)
            ).scalar_one_or_none()
            if existing_log is not None:
                return (
                    MutationResultItem(
                        idempotency_key=mut.idempotency_key,
                        entity_type="work_log",
                        operation="create",
                        entity_id=str(existing_log.id),
                        status="DUPLICATE_IGNORED",
                        duplicate=True,
                        record={
                            "id": existing_log.id,
                            "client_log_id": existing_log.client_log_id,
                            "work_order_id": existing_log.work_order_id,
                        },
                        message="FieldWorkLog with same client_log_id already exists.",
                    ),
                    None,
                    False,
                )

            wo_id_raw = payload.get("work_order_id") or mut.entity_id
            if wo_id_raw is None or not str(wo_id_raw).isdigit():
                return (
                    MutationResultItem(
                        idempotency_key=mut.idempotency_key,
                        entity_type="work_log",
                        operation=mut.operation,
                        entity_id=str(wo_id_raw or "unknown"),
                        status="REJECTED",
                        message="Valid numeric work_order_id is required for work_log.",
                    ),
                    None,
                    False,
                )
            wo_row = db.execute(
                select(WorkOrder.id, WorkOrder.substation_id).where(WorkOrder.id == int(wo_id_raw))
            ).first()
            wo_exists = wo_row[0] if wo_row is not None else None
            if (
                wo_row is not None
                and effective_substation is not None
                and str(wo_row[1]) != str(effective_substation)
            ):
                wo_exists = None  # out of scope: indistinguishable from "does not exist"
            if wo_exists is None:
                return (
                    MutationResultItem(
                        idempotency_key=mut.idempotency_key,
                        entity_type="work_log",
                        operation=mut.operation,
                        entity_id=str(wo_id_raw),
                        status="REJECTED",
                        message=f"Parent WorkOrder {wo_id_raw} does not exist.",
                    ),
                    None,
                    False,
                )

            wl = FieldWorkLog(
                client_log_id=client_log_id,
                work_order_id=int(wo_id_raw),
                technician_id=user.id,
                labor_hours=float(payload.get("labor_hours") or 0.0),
                repair_actions=str(payload.get("repair_actions") or "Field inspection completed."),
                replaced_components=payload.get("replaced_components"),
                client_created_at=effective_client_ts,
                created_at=server_now,
                updated_at=max(effective_client_ts, server_now),
            )
            db.add(wl)
            db.flush()
            return (
                MutationResultItem(
                    idempotency_key=mut.idempotency_key,
                    entity_type="work_log",
                    operation="create",
                    entity_id=str(wl.id),
                    status="APPLIED",
                    record={
                        "id": wl.id,
                        "client_log_id": wl.client_log_id,
                        "work_order_id": wl.work_order_id,
                        "labor_hours": wl.labor_hours,
                    },
                ),
                None,
                True,
            )

        # --- C. ASSET FIELD UPDATE (STATUS / HEALTH / GPS / INSPECTION) ---
        if mut.entity_type == "asset":
            ref = str(mut.entity_id or payload.get("asset_id") or payload.get("id") or "").strip()
            asset_stmt = select(Asset).options(selectinload(Asset.location))
            if ref.isdigit():
                asset_stmt = asset_stmt.where(Asset.id == int(ref))
            else:
                asset_stmt = asset_stmt.where(Asset.asset_id == ref)
            asset_obj = db.execute(asset_stmt).scalar_one_or_none()
            if (
                asset_obj is not None
                and effective_substation is not None
                and str(asset_obj.substation_id) != str(effective_substation)
            ):
                asset_obj = None  # out of scope: indistinguishable from "not found"

            if asset_obj is None:
                return (
                    MutationResultItem(
                        idempotency_key=mut.idempotency_key,
                        entity_type="asset",
                        operation=mut.operation,
                        entity_id=ref or "unknown",
                        status="REJECTED",
                        message=f"Asset '{ref}' not found on server.",
                    ),
                    None,
                    False,
                )

            server_ts = _to_utc(asset_obj.updated_at) or server_now
            protected = asset_obj.status in PROTECTED_ASSET_STATES
            has_conflict = (
                protected
                or (base_ts is not None and server_ts > base_ts)
                or (base_ts is None and server_ts > raw_client_ts)
            )

            changed_fields: List[str] = []
            for f in ("status", "health_score"):
                if f in payload and payload[f] is not None and getattr(asset_obj, f) != payload[f]:
                    changed_fields.append(f)
            if "latitude" in payload or "longitude" in payload:
                changed_fields.append("location")

            conflict_rec = None
            if has_conflict and changed_fields:
                winner, conflict_rec = SyncService._decide_conflict(
                    strategy=strategy,
                    idempotency_key=mut.idempotency_key,
                    entity_type="asset",
                    entity_id=asset_obj.asset_id,
                    client_ts=raw_client_ts,
                    server_ts=server_ts,
                    is_protected_state=protected,
                    is_clock_skewed=is_clock_skewed,
                    conflicting_fields=changed_fields,
                    server_snapshot=_asset_to_dict(asset_obj),
                )
                if winner == "SERVER":
                    return (
                        MutationResultItem(
                            idempotency_key=mut.idempotency_key,
                            entity_type="asset",
                            operation=mut.operation,
                            entity_id=asset_obj.asset_id,
                            status="CONFLICT_SERVER_WON",
                            conflict=conflict_rec,
                            record=_asset_to_dict(asset_obj),
                            message=conflict_rec.reason,
                        ),
                        conflict_rec,
                        False,
                    )

            if "status" in payload and payload["status"] is not None:
                asset_obj.status = str(payload["status"])
            if "health_score" in payload and payload["health_score"] is not None:
                asset_obj.health_score = float(payload["health_score"])
            if "latitude" in payload and "longitude" in payload:
                lat = float(payload["latitude"])
                lon = float(payload["longitude"])
                if asset_obj.location:
                    asset_obj.location.latitude = lat
                    asset_obj.location.longitude = lon
                else:
                    loc = Location(
                        name=f"{asset_obj.asset_id} Field GPS",
                        latitude=lat,
                        longitude=lon,
                    )
                    db.add(loc)
                    db.flush()
                    asset_obj.location_id = loc.id
                    asset_obj.location = loc
            asset_obj.last_inspection_date = effective_client_ts
            asset_obj.updated_at = max(effective_client_ts, server_now)
            db.flush()

            res_status = "CONFLICT_CLIENT_WON" if conflict_rec is not None else "APPLIED"
            return (
                MutationResultItem(
                    idempotency_key=mut.idempotency_key,
                    entity_type="asset",
                    operation=mut.operation,
                    entity_id=asset_obj.asset_id,
                    status=res_status,  # type: ignore[arg-type]
                    conflict=conflict_rec,
                    record=_asset_to_dict(asset_obj),
                ),
                conflict_rec,
                True,
            )

        # --- D. OFFLINE ALERT ACKNOWLEDGEMENT ---
        if mut.entity_type == "alert":
            ref = str(mut.entity_id or payload.get("alert_uid") or payload.get("alert_id") or "").strip()
            al_stmt = select(Alert)
            if ref.isdigit():
                al_stmt = al_stmt.where(Alert.id == int(ref))
            else:
                al_stmt = al_stmt.where(Alert.alert_uid == ref)
            alert_obj = db.execute(al_stmt).scalar_one_or_none()
            if (
                alert_obj is not None
                and effective_substation is not None
                and str(alert_obj.substation_id) != str(effective_substation)
            ):
                alert_obj = None  # out of scope: indistinguishable from "not found"
            if alert_obj is None:
                return (
                    MutationResultItem(
                        idempotency_key=mut.idempotency_key,
                        entity_type="alert",
                        operation="acknowledge",
                        entity_id=ref or "unknown",
                        status="REJECTED",
                        message=f"Alert '{ref}' not found.",
                    ),
                    None,
                    False,
                )
            if not alert_obj.acknowledged:
                alert_obj.acknowledged = True
                alert_obj.status = AlertStatus.ACKNOWLEDGED.value
                alert_obj.acknowledged_by_id = user.id
                alert_obj.acknowledged_at = effective_client_ts
                alert_obj.updated_at = max(effective_client_ts, server_now)
                db.flush()
            return (
                MutationResultItem(
                    idempotency_key=mut.idempotency_key,
                    entity_type="alert",
                    operation="acknowledge",
                    entity_id=alert_obj.alert_uid,
                    status="APPLIED",
                    record={
                        "alert_uid": alert_obj.alert_uid,
                        "status": alert_obj.status,
                        "acknowledged": alert_obj.acknowledged,
                    },
                ),
                None,
                True,
            )

        return (
            MutationResultItem(
                idempotency_key=mut.idempotency_key,
                entity_type=mut.entity_type,
                operation=mut.operation,
                entity_id=str(mut.entity_id or "unknown"),
                status="REJECTED",
                message=f"Unsupported entity_type '{mut.entity_type}'.",
            ),
            None,
            False,
        )

    @staticmethod
    def list_sync_logs(
        db: Session,
        user: User,
        *,
        device_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[SyncLogEntryResponse]:
        role_name = getattr(user.role, "name", None)
        stmt = select(SyncLog).order_by(SyncLog.sync_timestamp.desc(), SyncLog.id.desc()).limit(limit)
        if role_name == "Technician":
            stmt = stmt.where(SyncLog.user_id == user.id)
        if device_id:
            stmt = stmt.where(SyncLog.device_id == device_id)

        rows = db.execute(stmt).scalars().all()
        out: List[SyncLogEntryResponse] = []
        for row in rows:
            parsed_conflicts: List[Dict[str, Any]] = []
            if row.conflict_details:
                try:
                    parsed_conflicts = json.loads(row.conflict_details)
                except Exception:
                    parsed_conflicts = []
            out.append(
                SyncLogEntryResponse(
                    id=row.id,
                    device_id=row.device_id,
                    user_id=row.user_id,
                    direction=row.direction,
                    sync_timestamp=_to_utc(row.sync_timestamp) or datetime.now(timezone.utc),
                    records_pulled=row.records_pulled,
                    records_pushed=row.records_pushed,
                    conflicts=row.conflicts,
                    conflict_details=parsed_conflicts,
                    strategy_used=row.strategy_used,
                    payload_compressed=bool(row.payload_compressed),
                    duration_ms=row.duration_ms,
                )
            )
        return out
