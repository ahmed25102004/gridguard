"""
GridGuard AI - Model Registry & Immutable Hash-Chained Transition Audit Log
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Tracks:
  1. Model versions (`model_versions`): version_id, artifact paths (Joblib + ONNX +
     compiled preprocessor), training timestamp, validation metrics (Macro F1, RMSE,
     MAE, R2), dataset SHA-256 hash, lifecycle status, and on-disk retention flag.
  2. Immutable hash-chained audit trail (`model_transition_audit`): every lifecycle
     transition (`register`, `promote`, `demote`, `rollback`, `reject`) is chained
     with `prev_hash -> entry_hash` (SHA-256) so tampering or deletion is detected
     deterministically by `verify_audit_chain()`.
  3. Persistent 48-hour consecutive KS drift breach window (`drift_breach_state`) so
     drift monitoring state survives container restarts.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pandas as pd

GENESIS_HASH = "0" * 64

VALID_MODEL_STATUSES = frozenset(
    {"staging", "production", "archived", "rejected", "rolled_back"}
)
VALID_TRANSITIONS = frozenset(
    {"register", "promote", "demote", "rollback", "reject"}
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def compute_dataset_hash(
    dataset: Optional[pd.DataFrame] = None,
    file_path: Optional[str | Path] = None,
) -> str:
    """
    Compute a deterministic SHA-256 fingerprint for a training dataset.

    Prefers hashing the exact bytes of `file_path` when provided and readable;
    otherwise hashes canonical column headers + row values of `dataset`.
    """
    hasher = hashlib.sha256()
    if file_path is not None:
        path = Path(file_path)
        if path.is_file():
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    hasher.update(chunk)
            return hasher.hexdigest()

    if dataset is not None:
        cols = [str(c) for c in dataset.columns]
        hasher.update(json.dumps(cols, separators=(",", ":")).encode("utf-8"))
        hasher.update(f"|rows={len(dataset)}|".encode("utf-8"))
        row_hashes = pd.util.hash_pandas_object(dataset, index=False).to_numpy()
        hasher.update(row_hashes.tobytes())
        return hasher.hexdigest()

    raise ValueError("Either dataset DataFrame or readable file_path is required.")


@dataclass
class ModelVersionRecord:
    """Metadata record for a single versioned ML model in the registry."""

    version_id: str
    model_name: str
    status: str
    artifact_dir: str
    joblib_path: str
    onnx_path: Optional[str]
    gbr_onnx_path: Optional[str]
    preprocessor_path: Optional[str]
    training_timestamp: str
    dataset_hash: str
    training_rows: int
    validation_rows: int
    validation_macro_f1: float
    validation_rmse: float
    validation_mae: float
    validation_r2: float
    metrics: Dict[str, Any] = field(default_factory=dict)
    trigger_source: str = "manual"
    promoted_at: Optional[str] = None
    artifacts_on_disk: bool = True
    notes: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ModelTransitionEvent:
    """Immutable hash-chained audit entry recording a model lifecycle transition."""

    id: int
    timestamp: str
    transition_type: str
    from_version_id: Optional[str]
    to_version_id: Optional[str]
    actor: str
    reason: str
    metrics_snapshot: Dict[str, Any]
    prev_hash: str
    entry_hash: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AuditChainReport:
    """Result of verifying the SHA-256 integrity of `model_transition_audit`."""

    valid: bool
    checked_entries: int
    first_broken_id: Optional[int] = None
    reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DriftBreachState:
    """Persistent state of the consecutive KS drift breach window (48h rule)."""

    first_breach_at: Optional[str] = None
    last_evaluated_at: Optional[str] = None
    last_drifted_count: int = 0
    drifted_features: List[str] = field(default_factory=list)
    consecutive_hours: float = 0.0
    triggered_for_window: bool = False
    last_triggered_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def compute_transition_hash(
    *,
    timestamp: str,
    transition_type: str,
    from_version_id: Optional[str],
    to_version_id: Optional[str],
    actor: str,
    reason: str,
    metrics_snapshot: Dict[str, Any],
    prev_hash: str,
) -> str:
    """Deterministic SHA-256 digest over a transition audit record and its predecessor."""
    payload = {
        "timestamp": timestamp,
        "transition_type": transition_type,
        "from_version_id": from_version_id,
        "to_version_id": to_version_id,
        "actor": actor,
        "reason": reason,
        "metrics_snapshot": metrics_snapshot,
        "prev_hash": prev_hash,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ModelRegistry:
    """
    Thread-safe SQLite-backed Model Registry with append-only hash-chained
    transition audit logging and persistent drift-window state.
    """

    def __init__(self, registry_dir: str | Path) -> None:
        self.registry_dir = Path(registry_dir)
        self.registry_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.registry_dir / "registry.db"
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS model_versions (
                    version_id TEXT PRIMARY KEY,
                    model_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    artifact_dir TEXT NOT NULL,
                    joblib_path TEXT NOT NULL,
                    onnx_path TEXT,
                    gbr_onnx_path TEXT,
                    preprocessor_path TEXT,
                    training_timestamp TEXT NOT NULL,
                    dataset_hash TEXT NOT NULL,
                    training_rows INTEGER NOT NULL,
                    validation_rows INTEGER NOT NULL,
                    validation_macro_f1 REAL NOT NULL,
                    validation_rmse REAL NOT NULL,
                    validation_mae REAL NOT NULL,
                    validation_r2 REAL NOT NULL,
                    metrics_json TEXT NOT NULL,
                    trigger_source TEXT NOT NULL DEFAULT 'manual',
                    promoted_at TEXT,
                    artifacts_on_disk INTEGER NOT NULL DEFAULT 1,
                    notes TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_model_versions_status
                    ON model_versions (status, promoted_at DESC, training_timestamp DESC);

                CREATE TABLE IF NOT EXISTS model_transition_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    transition_type TEXT NOT NULL,
                    from_version_id TEXT,
                    to_version_id TEXT,
                    actor TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    metrics_snapshot_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    entry_hash TEXT NOT NULL
                );

                CREATE TRIGGER IF NOT EXISTS trg_model_audit_no_update
                BEFORE UPDATE ON model_transition_audit
                BEGIN
                    SELECT RAISE(ABORT, 'model_transition_audit is append-only and immutable');
                END;

                CREATE TRIGGER IF NOT EXISTS trg_model_audit_no_delete
                BEFORE DELETE ON model_transition_audit
                BEGIN
                    SELECT RAISE(ABORT, 'model_transition_audit is append-only and immutable');
                END;

                CREATE TABLE IF NOT EXISTS drift_breach_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    first_breach_at TEXT,
                    last_evaluated_at TEXT,
                    last_drifted_count INTEGER NOT NULL DEFAULT 0,
                    drifted_features_json TEXT NOT NULL DEFAULT '[]',
                    consecutive_hours REAL NOT NULL DEFAULT 0.0,
                    triggered_for_window INTEGER NOT NULL DEFAULT 0,
                    last_triggered_at TEXT
                );
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO drift_breach_state (
                    id, last_drifted_count, drifted_features_json,
                    consecutive_hours, triggered_for_window
                ) VALUES (1, 0, '[]', 0.0, 0)
                """
            )

    @staticmethod
    def _row_to_version(row: sqlite3.Row) -> ModelVersionRecord:
        return ModelVersionRecord(
            version_id=row["version_id"],
            model_name=row["model_name"],
            status=row["status"],
            artifact_dir=row["artifact_dir"],
            joblib_path=row["joblib_path"],
            onnx_path=row["onnx_path"],
            gbr_onnx_path=row["gbr_onnx_path"],
            preprocessor_path=row["preprocessor_path"],
            training_timestamp=row["training_timestamp"],
            dataset_hash=row["dataset_hash"],
            training_rows=int(row["training_rows"]),
            validation_rows=int(row["validation_rows"]),
            validation_macro_f1=float(row["validation_macro_f1"]),
            validation_rmse=float(row["validation_rmse"]),
            validation_mae=float(row["validation_mae"]),
            validation_r2=float(row["validation_r2"]),
            metrics=json.loads(row["metrics_json"]) if row["metrics_json"] else {},
            trigger_source=row["trigger_source"],
            promoted_at=row["promoted_at"],
            artifacts_on_disk=bool(row["artifacts_on_disk"]),
            notes=row["notes"],
        )

    @staticmethod
    def _row_to_audit(row: sqlite3.Row) -> ModelTransitionEvent:
        return ModelTransitionEvent(
            id=int(row["id"]),
            timestamp=row["timestamp"],
            transition_type=row["transition_type"],
            from_version_id=row["from_version_id"],
            to_version_id=row["to_version_id"],
            actor=row["actor"],
            reason=row["reason"],
            metrics_snapshot=(
                json.loads(row["metrics_snapshot_json"])
                if row["metrics_snapshot_json"]
                else {}
            ),
            prev_hash=row["prev_hash"],
            entry_hash=row["entry_hash"],
        )

    # ------------------------------------------------------------------ #
    # Version CRUD
    # ------------------------------------------------------------------ #
    def register_version(
        self,
        record: ModelVersionRecord,
        *,
        actor: str = "retraining_pipeline",
        reason: str = "Registered newly trained model artifact",
    ) -> ModelVersionRecord:
        if record.status not in VALID_MODEL_STATUSES:
            raise ValueError(f"Invalid model status: {record.status}")

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO model_versions (
                    version_id, model_name, status, artifact_dir, joblib_path,
                    onnx_path, gbr_onnx_path, preprocessor_path, training_timestamp,
                    dataset_hash, training_rows, validation_rows,
                    validation_macro_f1, validation_rmse, validation_mae, validation_r2,
                    metrics_json, trigger_source, promoted_at, artifacts_on_disk, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.version_id,
                    record.model_name,
                    record.status,
                    record.artifact_dir,
                    record.joblib_path,
                    record.onnx_path,
                    record.gbr_onnx_path,
                    record.preprocessor_path,
                    record.training_timestamp,
                    record.dataset_hash,
                    int(record.training_rows),
                    int(record.validation_rows),
                    float(record.validation_macro_f1),
                    float(record.validation_rmse),
                    float(record.validation_mae),
                    float(record.validation_r2),
                    json.dumps(record.metrics, sort_keys=True, default=str),
                    record.trigger_source,
                    record.promoted_at,
                    1 if record.artifacts_on_disk else 0,
                    record.notes,
                ),
            )
            self._append_audit_in_tx(
                conn,
                transition_type="register",
                from_version_id=None,
                to_version_id=record.version_id,
                actor=actor,
                reason=reason,
                metrics_snapshot={
                    "validation_macro_f1": record.validation_macro_f1,
                    "validation_rmse": record.validation_rmse,
                    "validation_r2": record.validation_r2,
                    "dataset_hash": record.dataset_hash,
                },
            )
        return record

    def update_version_status(
        self,
        version_id: str,
        *,
        status: str,
        promoted_at: Optional[str] = None,
        artifacts_on_disk: Optional[bool] = None,
        notes: Optional[str] = None,
        onnx_path: Optional[str] = None,
        gbr_onnx_path: Optional[str] = None,
        preprocessor_path: Optional[str] = None,
    ) -> Optional[ModelVersionRecord]:
        if status not in VALID_MODEL_STATUSES:
            raise ValueError(f"Invalid model status: {status}")

        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM model_versions WHERE version_id = ?",
                (version_id,),
            ).fetchone()
            if existing is None:
                return None

            new_promoted = promoted_at if promoted_at is not None else existing["promoted_at"]
            new_on_disk = (
                (1 if artifacts_on_disk else 0)
                if artifacts_on_disk is not None
                else existing["artifacts_on_disk"]
            )
            new_notes = notes if notes is not None else existing["notes"]
            new_onnx = onnx_path if onnx_path is not None else existing["onnx_path"]
            new_gbr = gbr_onnx_path if gbr_onnx_path is not None else existing["gbr_onnx_path"]
            new_prep = (
                preprocessor_path
                if preprocessor_path is not None
                else existing["preprocessor_path"]
            )

            conn.execute(
                """
                UPDATE model_versions
                SET status = ?, promoted_at = ?, artifacts_on_disk = ?, notes = ?,
                    onnx_path = ?, gbr_onnx_path = ?, preprocessor_path = ?
                WHERE version_id = ?
                """,
                (
                    status,
                    new_promoted,
                    new_on_disk,
                    new_notes,
                    new_onnx,
                    new_gbr,
                    new_prep,
                    version_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM model_versions WHERE version_id = ?",
                (version_id,),
            ).fetchone()
            return self._row_to_version(row) if row else None

    def mark_artifacts_pruned(self, version_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE model_versions SET artifacts_on_disk = 0 WHERE version_id = ?",
                (version_id,),
            )

    def get_version(self, version_id: str) -> Optional[ModelVersionRecord]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM model_versions WHERE version_id = ?",
                (version_id,),
            ).fetchone()
            return self._row_to_version(row) if row else None

    def get_production_version(self) -> Optional[ModelVersionRecord]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM model_versions
                WHERE status = 'production'
                ORDER BY promoted_at DESC, training_timestamp DESC
                LIMIT 1
                """
            ).fetchone()
            return self._row_to_version(row) if row else None

    def list_versions(
        self,
        *,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[ModelVersionRecord]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    """
                    SELECT * FROM model_versions
                    WHERE status = ?
                    ORDER BY training_timestamp DESC, version_id DESC
                    LIMIT ?
                    """,
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM model_versions
                    ORDER BY training_timestamp DESC, version_id DESC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
            return [self._row_to_version(r) for r in rows]

    def list_promoted_history(self, *, on_disk_only: bool = False) -> List[ModelVersionRecord]:
        """Return versions that were promoted to production, newest promotion first."""
        with self._lock, self._connect() as conn:
            sql = """
                SELECT * FROM model_versions
                WHERE promoted_at IS NOT NULL
            """
            if on_disk_only:
                sql += " AND artifacts_on_disk = 1"
            sql += " ORDER BY promoted_at DESC, training_timestamp DESC"
            rows = conn.execute(sql).fetchall()
            return [self._row_to_version(r) for r in rows]

    # ------------------------------------------------------------------ #
    # Immutable Hash-Chained Audit Log
    # ------------------------------------------------------------------ #
    def _append_audit_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        transition_type: str,
        from_version_id: Optional[str],
        to_version_id: Optional[str],
        actor: str,
        reason: str,
        metrics_snapshot: Optional[Dict[str, Any]] = None,
        timestamp: Optional[str] = None,
    ) -> ModelTransitionEvent:
        if transition_type not in VALID_TRANSITIONS:
            raise ValueError(f"Unsupported transition type: {transition_type}")

        ts = timestamp or _utc_now_iso()
        snap = metrics_snapshot or {}
        last_row = conn.execute(
            "SELECT entry_hash FROM model_transition_audit ORDER BY id DESC LIMIT 1"
        ).fetchone()
        prev_hash = last_row["entry_hash"] if last_row else GENESIS_HASH

        entry_hash = compute_transition_hash(
            timestamp=ts,
            transition_type=transition_type,
            from_version_id=from_version_id,
            to_version_id=to_version_id,
            actor=actor,
            reason=reason,
            metrics_snapshot=snap,
            prev_hash=prev_hash,
        )

        cur = conn.execute(
            """
            INSERT INTO model_transition_audit (
                timestamp, transition_type, from_version_id, to_version_id,
                actor, reason, metrics_snapshot_json, prev_hash, entry_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                transition_type,
                from_version_id,
                to_version_id,
                actor,
                reason,
                json.dumps(snap, sort_keys=True, default=str),
                prev_hash,
                entry_hash,
            ),
        )
        return ModelTransitionEvent(
            id=int(cur.lastrowid),
            timestamp=ts,
            transition_type=transition_type,
            from_version_id=from_version_id,
            to_version_id=to_version_id,
            actor=actor,
            reason=reason,
            metrics_snapshot=snap,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )

    def record_transition(
        self,
        *,
        transition_type: str,
        from_version_id: Optional[str],
        to_version_id: Optional[str],
        actor: str,
        reason: str,
        metrics_snapshot: Optional[Dict[str, Any]] = None,
    ) -> ModelTransitionEvent:
        """Append a signed SHA-256 transition record to the immutable audit log."""
        with self._lock, self._connect() as conn:
            return self._append_audit_in_tx(
                conn,
                transition_type=transition_type,
                from_version_id=from_version_id,
                to_version_id=to_version_id,
                actor=actor,
                reason=reason,
                metrics_snapshot=metrics_snapshot,
            )

    def list_audit_events(self, limit: int = 100) -> List[ModelTransitionEvent]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM model_transition_audit
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
            return [self._row_to_audit(r) for r in rows]

    def verify_audit_chain(self) -> AuditChainReport:
        """Walk the entire model transition audit trail and verify every SHA-256 link."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM model_transition_audit ORDER BY id ASC"
            ).fetchall()

        expected_prev = GENESIS_HASH
        checked = 0
        for row in rows:
            if row["prev_hash"] != expected_prev:
                return AuditChainReport(
                    valid=False,
                    checked_entries=checked,
                    first_broken_id=int(row["id"]),
                    reason="prev_hash mismatch (entry removed, inserted, or reordered)",
                )
            snap = (
                json.loads(row["metrics_snapshot_json"])
                if row["metrics_snapshot_json"]
                else {}
            )
            recomputed = compute_transition_hash(
                timestamp=row["timestamp"],
                transition_type=row["transition_type"],
                from_version_id=row["from_version_id"],
                to_version_id=row["to_version_id"],
                actor=row["actor"],
                reason=row["reason"],
                metrics_snapshot=snap,
                prev_hash=row["prev_hash"],
            )
            if recomputed != row["entry_hash"]:
                return AuditChainReport(
                    valid=False,
                    checked_entries=checked,
                    first_broken_id=int(row["id"]),
                    reason="entry_hash mismatch (audit entry content was modified)",
                )
            expected_prev = row["entry_hash"]
            checked += 1

        return AuditChainReport(valid=True, checked_entries=checked)

    # ------------------------------------------------------------------ #
    # Persistent 48-Hour Drift Window State
    # ------------------------------------------------------------------ #
    def get_drift_state(self) -> DriftBreachState:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM drift_breach_state WHERE id = 1"
            ).fetchone()
            if row is None:
                return DriftBreachState()
            return DriftBreachState(
                first_breach_at=row["first_breach_at"],
                last_evaluated_at=row["last_evaluated_at"],
                last_drifted_count=int(row["last_drifted_count"]),
                drifted_features=json.loads(row["drifted_features_json"] or "[]"),
                consecutive_hours=float(row["consecutive_hours"]),
                triggered_for_window=bool(row["triggered_for_window"]),
                last_triggered_at=row["last_triggered_at"],
            )

    def save_drift_state(self, state: DriftBreachState) -> DriftBreachState:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE drift_breach_state
                SET first_breach_at = ?,
                    last_evaluated_at = ?,
                    last_drifted_count = ?,
                    drifted_features_json = ?,
                    consecutive_hours = ?,
                    triggered_for_window = ?,
                    last_triggered_at = ?
                WHERE id = 1
                """,
                (
                    state.first_breach_at,
                    state.last_evaluated_at,
                    int(state.last_drifted_count),
                    json.dumps(list(state.drifted_features)),
                    float(state.consecutive_hours),
                    1 if state.triggered_for_window else 0,
                    state.last_triggered_at,
                ),
            )
        return state
