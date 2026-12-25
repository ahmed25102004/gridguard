from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from openpyxl import load_workbook
from sqlalchemy.orm import Session

from ..models.asset import Asset, AssetStatus, AssetType
from ..models.data_import import ImportBatch
from ..models.substation import Substation
from ..models.telemetry import TelemetryReading
from ..models.work_order import WorkOrder, WorkOrderPriority, WorkOrderStatus

VALID_ENTITY_TYPES = frozenset({"assets", "telemetry", "fault_logs"})
ALLOWED_ASSET_TYPES = {e.value.lower(): e.value for e in AssetType}
ALLOWED_ASSET_STATUSES = {e.value.lower(): e.value for e in AssetStatus}
ALLOWED_WO_PRIORITIES = {e.value.lower(): e.value for e in WorkOrderPriority}
ALLOWED_WO_STATUSES = {e.value.lower(): e.value for e in WorkOrderStatus}

# Target schemas & automatic header alias matching
TARGET_FIELDS: Dict[str, Dict[str, List[str]]] = {
    "assets": {
        "asset_id": ["asset_id", "asset_code", "code", "tag", "equipment_id", "id"],
        "name": ["name", "asset_name", "equipment_name", "title", "description"],
        "asset_type": ["asset_type", "type", "category", "equipment_type"],
        "manufacturer": ["manufacturer", "oem", "vendor", "make", "brand"],
        "model_number": ["model_number", "model", "part_number"],
        "serial_number": ["serial_number", "serial", "sn"],
        "capacity_kva": ["capacity_kva", "kva", "rated_kva", "capacity", "rating_kva"],
        "voltage_rating_kv": ["voltage_rating_kv", "voltage_kv", "kv", "rated_kv", "nominal_kv"],
        "status": ["status", "state", "operational_status"],
        "substation_code": ["substation_code", "substation", "station_code", "site_code"],
    },
    "telemetry": {
        "asset_code": ["asset_code", "asset_id", "tag", "equipment_id", "meter_id"],
        "recorded_at": ["recorded_at", "timestamp", "time", "datetime", "date", "ts"],
        "voltage_rms": ["voltage_rms", "voltage", "voltage_v", "v_rms", "volts"],
        "voltage_kv": ["voltage_kv", "kv"],
        "current_a": ["current_a", "current", "amps", "i_rms", "amperage"],
        "power_w": ["power_w", "power", "active_power_w", "watts"],
        "power_kw": ["power_kw", "active_power_kw", "kw"],
        "temperature_c": ["temperature_c", "temp_c", "oil_temp_c", "oil_temp", "temperature", "temp"],
        "load_percent": ["load_percent", "load_pct", "load", "loading_percent", "utilization"],
        "frequency_hz": ["frequency_hz", "freq_hz", "frequency", "hz"],
        "power_factor": ["power_factor", "pf", "cos_phi"],
        "sf6_pressure_bar": ["sf6_pressure_bar", "sf6_bar", "sf6_pressure", "gas_pressure"],
    },
    "fault_logs": {
        "work_order_number": ["work_order_number", "wo_number", "ticket_id", "incident_id", "fault_id"],
        "asset_code": ["asset_code", "asset_id", "equipment_id", "tag"],
        "title": ["title", "fault_title", "summary", "issue", "event"],
        "description": ["description", "details", "fault_description", "notes"],
        "priority": ["priority", "severity", "criticality"],
        "outage_cause": ["outage_cause", "cause", "root_cause", "fault_type"],
        "affected_customers_count": ["affected_customers_count", "affected_customers", "customers_affected"],
        "status": ["status", "state"],
        "scheduled_date": ["scheduled_date", "fault_date", "occurred_at", "timestamp", "date"],
        "completed_date": ["completed_date", "resolved_at", "restored_at", "closed_at"],
        "resolution_notes": ["resolution_notes", "corrective_action", "resolution", "action_taken"],
    },
}


def parse_tabular_file(filename: str, content: bytes) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Parses CSV or Excel (.xlsx) bytes into (headers, list_of_row_dicts)."""
    lower = (filename or "").lower()
    if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        try:
            raw_headers = next(rows_iter)
        except StopIteration:
            return [], []
        headers = [str(h).strip() if h is not None else "" for h in raw_headers]
        headers = [h for h in headers if h]
        records: List[Dict[str, Any]] = []
        for raw_row in rows_iter:
            if not raw_row or all(v is None or str(v).strip() == "" for v in raw_row):
                continue
            row_dict: Dict[str, Any] = {}
            for idx, header in enumerate(headers):
                val = raw_row[idx] if idx < len(raw_row) else None
                row_dict[header] = val
            records.append(row_dict)
        wb.close()
        return headers, records

    # CSV fallback with UTF-8-SIG / UTF-8 / Latin-1 decoding
    text: Optional[str] = None
    for enc in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("Unable to decode CSV file encoding.")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return [], []
    headers = [h.strip() for h in reader.fieldnames if h and h.strip()]
    records = []
    for raw_row in reader:
        cleaned = {
            (k.strip() if k else ""): (v.strip() if isinstance(v, str) else v)
            for k, v in raw_row.items()
            if k and k.strip()
        }
        if any(v not in (None, "") for v in cleaned.values()):
            records.append(cleaned)
    return headers, records


def suggest_column_mapping(entity_type: str, headers: List[str]) -> Dict[str, str]:
    """Matches uploaded CSV/Excel headers to canonical GridGuard fields."""
    if entity_type not in TARGET_FIELDS:
        return {}
    normalized_headers = {h.strip().lower().replace(" ", "_").replace("-", "_"): h for h in headers}
    mapping: Dict[str, str] = {}
    for target_field, aliases in TARGET_FIELDS[entity_type].items():
        for alias in aliases:
            if alias in normalized_headers:
                mapping[target_field] = normalized_headers[alias]
                break
    return mapping


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except (ValueError, TypeError):
        raise ValueError(f"Invalid numeric value '{val}'")


def _to_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    f = _to_float(val)
    return int(round(f)) if f is not None else None


def _to_utc_datetime(val: Any, tz_offset_hours: float = 0.0) -> Optional[datetime]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        dt = val
    else:
        raw = str(val).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = None
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            for fmt in (
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
                "%Y/%m/%d %H:%M:%S",
                "%d/%m/%Y %H:%M:%S",
                "%d/%m/%Y %H:%M",
                "%Y-%m-%d",
                "%d/%m/%Y",
            ):
                try:
                    dt = datetime.strptime(raw, fmt)
                    break
                except ValueError:
                    continue
        if dt is None:
            raise ValueError(f"Unrecognized timestamp format '{val}'")

    if dt.tzinfo is None:
        tz = timezone(timedelta(hours=tz_offset_hours))
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc)


def _mapped_value(row: Dict[str, Any], mapping: Dict[str, str], target: str) -> Any:
    source_col = mapping.get(target)
    if not source_col:
        return None
    val = row.get(source_col)
    if isinstance(val, str):
        val = val.strip()
        return val if val != "" else None
    return val


class DataImportService:
    """
    Production station data onboarding engine supporting:
    - CSV & Excel (.xlsx) ingestion for Assets, Historical Telemetry, Fault Logs
    - Interactive column mapping + Dry-Run validation report
    - Idempotent deduplication + full atomic batch rollback
    - Station Data Quality metrics (completeness, gaps, range anomalies, duplicates)
    """

    @staticmethod
    def preview_file(filename: str, content: bytes, entity_type: str) -> Dict[str, Any]:
        if entity_type not in VALID_ENTITY_TYPES:
            raise ValueError(f"Unsupported entity_type '{entity_type}'.")
        headers, rows = parse_tabular_file(filename, content)
        suggested = suggest_column_mapping(entity_type, headers)
        return {
            "filename": filename,
            "entity_type": entity_type,
            "headers": headers,
            "total_rows": len(rows),
            "suggested_mapping": suggested,
            "target_fields": list(TARGET_FIELDS[entity_type].keys()),
            "sample_rows": rows[:5],
        }

    @staticmethod
    def execute_import(
        db: Session,
        *,
        entity_type: str,
        filename: str,
        content: bytes,
        column_mapping: Optional[Dict[str, str]],
        dry_run: bool,
        uploaded_by_id: Optional[int],
        default_substation_id: Optional[int] = None,
        timezone_offset_hours: float = 0.0,
    ) -> Dict[str, Any]:
        if entity_type not in VALID_ENTITY_TYPES:
            raise ValueError(f"Unsupported entity_type '{entity_type}'.")

        headers, rows = parse_tabular_file(filename, content)
        effective_mapping = column_mapping or suggest_column_mapping(entity_type, headers)
        file_sha256 = hashlib.sha256(content).hexdigest()
        batch_id = f"IMP-{uuid.uuid4().hex[:12].upper()}"

        substations_by_code = {
            s.code.upper(): s for s in db.query(Substation).all() if s.code
        }
        assets_by_code = {
            a.asset_id.upper(): a for a in db.query(Asset).all() if a.asset_id
        }

        errors: List[Dict[str, Any]] = []
        preview_normalized: List[Dict[str, Any]] = []
        valid_count = 0
        inserted_ids: List[int] = []
        skipped_duplicates = 0

        if entity_type == "assets":
            seen_codes: set[str] = set()
            for idx, row in enumerate(rows, start=2):
                try:
                    asset_code = _mapped_value(row, effective_mapping, "asset_id")
                    name = _mapped_value(row, effective_mapping, "name")
                    if not asset_code or not name:
                        raise ValueError("Required fields 'asset_id' and 'name' must be non-empty.")

                    code_key = str(asset_code).upper()
                    if code_key in seen_codes:
                        skipped_duplicates += 1
                        continue
                    seen_codes.add(code_key)

                    raw_type = str(_mapped_value(row, effective_mapping, "asset_type") or "Transformer")
                    norm_type = ALLOWED_ASSET_TYPES.get(raw_type.lower())
                    if not norm_type:
                        raise ValueError(
                            f"Invalid asset_type '{raw_type}'. Allowed: {list(ALLOWED_ASSET_TYPES.values())}"
                        )

                    raw_status = str(_mapped_value(row, effective_mapping, "status") or "Active")
                    norm_status = ALLOWED_ASSET_STATUSES.get(raw_status.lower())
                    if not norm_status:
                        raise ValueError(
                            f"Invalid status '{raw_status}'. Allowed: {list(ALLOWED_ASSET_STATUSES.values())}"
                        )

                    manufacturer = str(_mapped_value(row, effective_mapping, "manufacturer") or "Unknown OEM")
                    model_number = _mapped_value(row, effective_mapping, "model_number")
                    serial_number = _mapped_value(row, effective_mapping, "serial_number")
                    capacity_kva = _to_float(_mapped_value(row, effective_mapping, "capacity_kva"))
                    voltage_kv = _to_float(_mapped_value(row, effective_mapping, "voltage_rating_kv"))

                    if capacity_kva is not None and capacity_kva < 0:
                        raise ValueError("capacity_kva cannot be negative.")
                    if voltage_kv is not None and (voltage_kv <= 0 or voltage_kv > 1500):
                        raise ValueError("voltage_rating_kv out of realistic range (0..1500 kV).")

                    sub_code = _mapped_value(row, effective_mapping, "substation_code")
                    sub_id = default_substation_id
                    if sub_code and str(sub_code).upper() in substations_by_code:
                        sub_id = substations_by_code[str(sub_code).upper()].id
                    if sub_id is None:
                        first_sub = db.query(Substation).first()
                        if not first_sub:
                            raise ValueError("No substation specified and none exist in database.")
                        sub_id = first_sub.id

                    valid_count += 1
                    normalized = {
                        "asset_id": str(asset_code),
                        "name": str(name),
                        "asset_type": norm_type,
                        "manufacturer": manufacturer,
                        "model_number": str(model_number) if model_number else None,
                        "serial_number": str(serial_number) if serial_number else None,
                        "capacity_kva": capacity_kva,
                        "voltage_rating_kv": voltage_kv,
                        "status": norm_status,
                        "substation_id": sub_id,
                    }
                    if len(preview_normalized) < 10:
                        preview_normalized.append(normalized)

                    if not dry_run:
                        if code_key in assets_by_code:
                            skipped_duplicates += 1
                            continue
                        obj = Asset(**normalized)
                        db.add(obj)
                        db.flush()
                        inserted_ids.append(obj.id)
                        assets_by_code[code_key] = obj
                except Exception as exc:
                    errors.append({"row": idx, "error": str(exc)})

        elif entity_type == "telemetry":
            seen_keys: set[Tuple[str, str]] = set()
            for idx, row in enumerate(rows, start=2):
                try:
                    asset_code = _mapped_value(row, effective_mapping, "asset_code")
                    if not asset_code:
                        raise ValueError("Required field 'asset_code' is missing.")
                    code_str = str(asset_code)

                    recorded_at = _to_utc_datetime(
                        _mapped_value(row, effective_mapping, "recorded_at"),
                        tz_offset_hours=timezone_offset_hours,
                    )
                    if recorded_at is None:
                        recorded_at = datetime.now(timezone.utc)

                    dedup_key = (code_str.upper(), recorded_at.isoformat())
                    if dedup_key in seen_keys:
                        skipped_duplicates += 1
                        continue
                    seen_keys.add(dedup_key)

                    voltage_rms = _to_float(_mapped_value(row, effective_mapping, "voltage_rms"))
                    voltage_kv = _to_float(_mapped_value(row, effective_mapping, "voltage_kv"))
                    if voltage_rms is None and voltage_kv is not None:
                        voltage_rms = round(voltage_kv * 1000.0, 2)

                    current_a = _to_float(_mapped_value(row, effective_mapping, "current_a"))
                    power_w = _to_float(_mapped_value(row, effective_mapping, "power_w"))
                    power_kw = _to_float(_mapped_value(row, effective_mapping, "power_kw"))
                    if power_w is None and power_kw is not None:
                        power_w = round(power_kw * 1000.0, 2)

                    temp_c = _to_float(_mapped_value(row, effective_mapping, "temperature_c"))
                    load_pct = _to_float(_mapped_value(row, effective_mapping, "load_percent"))
                    freq_hz = _to_float(_mapped_value(row, effective_mapping, "frequency_hz"))
                    pf = _to_float(_mapped_value(row, effective_mapping, "power_factor"))
                    sf6_bar = _to_float(_mapped_value(row, effective_mapping, "sf6_pressure_bar"))

                    # Physical sanity bounds
                    if temp_c is not None and not (-50.0 <= temp_c <= 250.0):
                        raise ValueError(f"temperature_c={temp_c} out of physical bounds (-50..250°C).")
                    if load_pct is not None and not (0.0 <= load_pct <= 250.0):
                        raise ValueError(f"load_percent={load_pct} out of physical bounds (0..250%).")
                    if freq_hz is not None and not (40.0 <= freq_hz <= 70.0):
                        raise ValueError(f"frequency_hz={freq_hz} out of physical bounds (40..70 Hz).")
                    if pf is not None and not (0.0 <= pf <= 1.0):
                        raise ValueError(f"power_factor={pf} out of bounds (0.0..1.0).")

                    matched_asset = assets_by_code.get(code_str.upper())
                    sub_id = matched_asset.substation_id if matched_asset else default_substation_id

                    valid_count += 1
                    normalized = {
                        "asset_code": code_str,
                        "asset_pk": matched_asset.id if matched_asset else None,
                        "substation_id": sub_id,
                        "asset_type": matched_asset.asset_type if matched_asset else None,
                        "voltage_rms": voltage_rms,
                        "current_a": current_a,
                        "power_w": power_w,
                        "temperature_c": temp_c,
                        "load_percent": load_pct,
                        "frequency_hz": freq_hz,
                        "power_factor": pf,
                        "sf6_pressure_bar": sf6_bar,
                        "source": f"historian_import:{batch_id}",
                        "recorded_at": recorded_at,
                    }
                    if len(preview_normalized) < 10:
                        preview_normalized.append({**normalized, "recorded_at": recorded_at.isoformat()})

                    if not dry_run:
                        exists = (
                            db.query(TelemetryReading.id)
                            .filter(
                                TelemetryReading.asset_code == code_str,
                                TelemetryReading.recorded_at == recorded_at,
                            )
                            .first()
                        )
                        if exists:
                            skipped_duplicates += 1
                            continue
                        obj = TelemetryReading(**normalized)
                        db.add(obj)
                        db.flush()
                        inserted_ids.append(obj.id)
                except Exception as exc:
                    errors.append({"row": idx, "error": str(exc)})

        elif entity_type == "fault_logs":
            if uploaded_by_id is None:
                raise ValueError("uploaded_by_id is required to import fault logs.")
            seen_wo_nums: set[str] = set()
            for idx, row in enumerate(rows, start=2):
                try:
                    title = _mapped_value(row, effective_mapping, "title")
                    if not title:
                        raise ValueError("Required field 'title' is missing.")

                    asset_code = _mapped_value(row, effective_mapping, "asset_code")
                    matched_asset = assets_by_code.get(str(asset_code).upper()) if asset_code else None
                    sub_id = matched_asset.substation_id if matched_asset else default_substation_id

                    wo_num = _mapped_value(row, effective_mapping, "work_order_number")
                    if wo_num:
                        wo_num = str(wo_num)
                        if wo_num in seen_wo_nums:
                            skipped_duplicates += 1
                            continue
                        seen_wo_nums.add(wo_num)

                    raw_prio = str(_mapped_value(row, effective_mapping, "priority") or "High")
                    norm_prio = ALLOWED_WO_PRIORITIES.get(raw_prio.lower(), "High")
                    raw_status = str(_mapped_value(row, effective_mapping, "status") or "Completed")
                    norm_status = ALLOWED_WO_STATUSES.get(raw_status.lower(), "Completed")

                    sched_dt = _to_utc_datetime(
                        _mapped_value(row, effective_mapping, "scheduled_date"),
                        tz_offset_hours=timezone_offset_hours,
                    )
                    comp_dt = _to_utc_datetime(
                        _mapped_value(row, effective_mapping, "completed_date"),
                        tz_offset_hours=timezone_offset_hours,
                    )
                    affected = _to_int(_mapped_value(row, effective_mapping, "affected_customers_count")) or 0

                    valid_count += 1
                    normalized = {
                        "work_order_number": wo_num,
                        "title": str(title)[:200],
                        "description": str(_mapped_value(row, effective_mapping, "description") or ""),
                        "resolution_notes": _mapped_value(row, effective_mapping, "resolution_notes"),
                        "equipment_id": str(asset_code) if asset_code else None,
                        "asset_id": matched_asset.id if matched_asset else None,
                        "substation_id": sub_id,
                        "status": norm_status,
                        "priority": norm_prio,
                        "outage_cause": _mapped_value(row, effective_mapping, "outage_cause"),
                        "affected_customers_count": max(0, affected),
                        "created_by_id": uploaded_by_id,
                        "scheduled_date": sched_dt,
                        "completed_date": comp_dt,
                        "completed_at": comp_dt,
                    }
                    if len(preview_normalized) < 10:
                        preview_normalized.append(
                            {
                                **normalized,
                                "scheduled_date": sched_dt.isoformat() if sched_dt else None,
                                "completed_date": comp_dt.isoformat() if comp_dt else None,
                                "completed_at": comp_dt.isoformat() if comp_dt else None,
                            }
                        )

                    if not dry_run:
                        if wo_num:
                            exists = (
                                db.query(WorkOrder.id)
                                .filter(WorkOrder.work_order_number == wo_num)
                                .first()
                            )
                            if exists:
                                skipped_duplicates += 1
                                continue
                        obj = WorkOrder(**normalized)
                        db.add(obj)
                        db.flush()
                        inserted_ids.append(obj.id)
                except Exception as exc:
                    errors.append({"row": idx, "error": str(exc)})

        batch = ImportBatch(
            batch_id=batch_id,
            entity_type=entity_type,
            filename=filename,
            file_sha256=file_sha256,
            substation_id=default_substation_id,
            uploaded_by_id=uploaded_by_id,
            status="DRY_RUN" if dry_run else "COMMITTED",
            total_rows=len(rows),
            valid_rows=valid_count,
            rejected_rows=len(errors),
            inserted_count=len(inserted_ids),
            skipped_duplicates=skipped_duplicates,
            column_mapping_json=json.dumps(effective_mapping),
            validation_errors_json=json.dumps(errors[:100]),
            inserted_ids_json=json.dumps(inserted_ids),
        )
        if not dry_run:
            db.add(batch)
            db.commit()
            db.refresh(batch)

        return {
            "batch_id": batch_id,
            "entity_type": entity_type,
            "filename": filename,
            "file_sha256": file_sha256,
            "status": "DRY_RUN" if dry_run else "COMMITTED",
            "dry_run": dry_run,
            "total_rows": len(rows),
            "valid_rows": valid_count,
            "rejected_rows": len(errors),
            "inserted_count": len(inserted_ids),
            "skipped_duplicates": skipped_duplicates,
            "column_mapping": effective_mapping,
            "errors": errors[:100],
            "preview_rows": preview_normalized,
        }

    @staticmethod
    def rollback_batch(db: Session, batch_id: str) -> Dict[str, Any]:
        batch = db.query(ImportBatch).filter(ImportBatch.batch_id == batch_id).first()
        if not batch:
            raise LookupError(f"Import batch '{batch_id}' not found.")
        if batch.status == "ROLLED_BACK":
            raise ValueError(f"Import batch '{batch_id}' has already been rolled back.")
        if batch.status != "COMMITTED":
            raise ValueError(f"Only COMMITTED batches can be rolled back (status='{batch.status}').")

        ids = json.loads(batch.inserted_ids_json or "[]")
        deleted_count = 0
        if ids:
            model_cls = {
                "assets": Asset,
                "telemetry": TelemetryReading,
                "fault_logs": WorkOrder,
            }.get(batch.entity_type)
            if model_cls is not None:
                deleted_count = (
                    db.query(model_cls)
                    .filter(model_cls.id.in_(ids))
                    .delete(synchronize_session=False)
                )

        batch.status = "ROLLED_BACK"
        batch.rolled_back_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(batch)

        return {
            "batch_id": batch.batch_id,
            "entity_type": batch.entity_type,
            "status": batch.status,
            "deleted_count": deleted_count,
            "rolled_back_at": batch.rolled_back_at.isoformat() if batch.rolled_back_at else None,
        }

    @staticmethod
    def compute_data_quality(
        db: Session,
        substation_id: Optional[int] = None,
        gap_threshold_minutes: int = 120,
    ) -> Dict[str, Any]:
        """
        Computes station-wide and per-asset data quality indicators:
        - Field completeness (%)
        - Out-of-range physical readings count
        - Duplicate (asset_code, recorded_at) reading count
        - Timestamp gaps exceeding `gap_threshold_minutes`
        """
        asset_q = db.query(Asset)
        reading_q = db.query(TelemetryReading)
        if substation_id is not None:
            asset_q = asset_q.filter(Asset.substation_id == substation_id)
            reading_q = reading_q.filter(TelemetryReading.substation_id == substation_id)

        assets = asset_q.all()
        readings = reading_q.order_by(TelemetryReading.asset_code, TelemetryReading.recorded_at).all()

        by_asset: Dict[str, List[TelemetryReading]] = defaultdict(list)
        for r in readings:
            by_asset[r.asset_code].append(r)

        metric_fields = (
            "voltage_rms",
            "current_a",
            "power_w",
            "temperature_c",
            "load_percent",
            "frequency_hz",
        )

        asset_reports: List[Dict[str, Any]] = []
        total_out_of_range = 0
        total_duplicates = 0
        total_gaps = 0
        completeness_scores: List[float] = []

        all_codes = sorted({a.asset_id for a in assets} | set(by_asset.keys()))
        asset_meta = {a.asset_id: a for a in assets}

        for code in all_codes:
            rows = by_asset.get(code, [])
            meta = asset_meta.get(code)
            if not rows:
                asset_reports.append(
                    {
                        "asset_code": code,
                        "asset_name": meta.name if meta else code,
                        "asset_type": meta.asset_type if meta else "Unknown",
                        "substation_id": meta.substation_id if meta else substation_id,
                        "reading_count": 0,
                        "completeness_pct": 0.0,
                        "out_of_range_count": 0,
                        "duplicate_count": 0,
                        "time_gap_count": 0,
                        "latest_reading_at": None,
                        "quality_status": "NO_DATA",
                    }
                )
                completeness_scores.append(0.0)
                continue

            filled = 0
            possible = len(rows) * len(metric_fields)
            out_of_range = 0
            seen_ts: set[str] = set()
            duplicates = 0
            gaps = 0
            prev_ts: Optional[datetime] = None

            for r in rows:
                for field in metric_fields:
                    if getattr(r, field, None) is not None:
                        filled += 1

                # Physical range checks
                if (
                    (r.temperature_c is not None and not (-30.0 <= r.temperature_c <= 200.0))
                    or (r.load_percent is not None and not (0.0 <= r.load_percent <= 200.0))
                    or (r.frequency_hz is not None and not (45.0 <= r.frequency_hz <= 65.0))
                    or (r.current_a is not None and r.current_a < 0)
                ):
                    out_of_range += 1

                ts = r.recorded_at
                if ts is not None:
                    ts_key = ts.isoformat()
                    if ts_key in seen_ts:
                        duplicates += 1
                    else:
                        seen_ts.add(ts_key)
                    if prev_ts is not None:
                        delta_min = (ts - prev_ts).total_seconds() / 60.0
                        if delta_min > gap_threshold_minutes:
                            gaps += 1
                    prev_ts = ts

            comp_pct = round((filled / possible) * 100.0, 1) if possible > 0 else 0.0
            completeness_scores.append(comp_pct)
            total_out_of_range += out_of_range
            total_duplicates += duplicates
            total_gaps += gaps

            if comp_pct >= 90.0 and out_of_range == 0 and duplicates == 0:
                q_status = "HEALTHY"
            elif comp_pct >= 60.0:
                q_status = "WARNING"
            else:
                q_status = "CRITICAL"

            asset_reports.append(
                {
                    "asset_code": code,
                    "asset_name": meta.name if meta else code,
                    "asset_type": meta.asset_type if meta else (rows[-1].asset_type or "Unknown"),
                    "substation_id": meta.substation_id if meta else rows[-1].substation_id,
                    "reading_count": len(rows),
                    "completeness_pct": comp_pct,
                    "out_of_range_count": out_of_range,
                    "duplicate_count": duplicates,
                    "time_gap_count": gaps,
                    "latest_reading_at": rows[-1].recorded_at.isoformat() if rows[-1].recorded_at else None,
                    "quality_status": q_status,
                }
            )

        avg_completeness = (
            round(sum(completeness_scores) / len(completeness_scores), 1)
            if completeness_scores
            else 0.0
        )
        penalty = min(40.0, total_out_of_range * 2.0 + total_duplicates * 1.5 + total_gaps * 1.0)
        overall_score = round(max(0.0, avg_completeness - penalty), 1)

        return {
            "substation_id": substation_id,
            "total_assets": len(all_codes),
            "assets_with_telemetry": sum(1 for a in asset_reports if a["reading_count"] > 0),
            "total_readings": len(readings),
            "avg_completeness_pct": avg_completeness,
            "overall_quality_score": overall_score,
            "total_out_of_range": total_out_of_range,
            "total_duplicates": total_duplicates,
            "total_time_gaps": total_gaps,
            "gap_threshold_minutes": gap_threshold_minutes,
            "assets": asset_reports,
        }
