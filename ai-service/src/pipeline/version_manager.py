"""
GridGuard AI - Model Version Manager, Rollback Guard & Disk Retention
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Responsibilities:
  1. Versioned on-disk artifact management (`Joblib` bundle + `ONNX` graphs +
     `compiled_preprocessor.json` + atomic `active_production.json` pointer).
  2. Automated Rollback Guard: rejects any newly trained candidate whose
     validation Macro F1 drops below the active production model by > 0.02.
  3. Last-3 Production Retention Policy: keeps the last 3 promoted production
     model versions on disk for instant zero-downtime rollback and prunes older
     artifact directories while retaining full registry metadata and audit logs.
  4. Instant Rollback & Live ONNX Hot-Swap: switches production pointer and
     reloads `OnnxTabularPredictor` atomically while logging immutable
     `promote`, `demote`, `rollback`, and `reject` audit entries.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import joblib
import numpy as np
import onnx
from onnxmltools import convert_lightgbm
from onnxmltools.convert.common.data_types import FloatTensorType as OnnxMlFloatTensorType
from skl2onnx import convert_sklearn
from skl2onnx.common.data_types import FloatTensorType as SklFloatTensorType

from ..inference.onnx_exporter import (
    DEFAULT_PARITY_TOLERANCE,
    GBR_ONNX_FILENAME,
    LIGHTGBM_ONNX_FILENAME,
    PREPROCESSOR_SPEC_FILENAME,
    extract_compiled_preprocessor_spec,
    verify_onnx_parity,
)
from .model_registry import ModelRegistry, ModelVersionRecord

logger = logging.getLogger(__name__)

JOBLIB_BUNDLE_FILENAME = "model_bundle.joblib"
VERSION_METADATA_FILENAME = "metadata.json"
ACTIVE_POINTER_FILENAME = "active_production.json"

DEFAULT_MAX_MACRO_F1_DROP = 0.02
DEFAULT_MAX_PRODUCTION_VERSIONS = 3


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat(timespec="microseconds")


@dataclass
class PromotionDecision:
    """Result of evaluating a candidate model against the Rollback Guard."""

    candidate_version_id: str
    promoted: bool
    rejected_by_guard: bool
    previous_production_version_id: Optional[str]
    active_production_version_id: Optional[str]
    candidate_macro_f1: float
    production_macro_f1: Optional[float]
    f1_delta: Optional[float]
    max_allowed_f1_drop: float
    reason: str
    pruned_versions: List[str] = field(default_factory=list)
    hot_reloaded: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RollbackResult:
    """Result of an instant rollback to a retained production model version."""

    rolled_back: bool
    from_version_id: str
    to_version_id: str
    reason: str
    hot_reloaded: bool
    retained_versions_on_disk: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class VersionManager:
    """
    Coordinates versioned disk storage, Rollback Guard promotion gating,
    last-3 production retention, instant rollback, and live ONNX hot-reloading.
    """

    def __init__(
        self,
        registry: ModelRegistry,
        *,
        max_macro_f1_drop: float = DEFAULT_MAX_MACRO_F1_DROP,
        max_production_versions: int = DEFAULT_MAX_PRODUCTION_VERSIONS,
        hot_reload_callback: Optional[Callable[[Path], None]] = None,
    ) -> None:
        self.registry = registry
        self.registry_dir = registry.registry_dir
        self.versions_dir = self.registry_dir / "versions"
        self.versions_dir.mkdir(parents=True, exist_ok=True)
        self.active_pointer_path = self.registry_dir / ACTIVE_POINTER_FILENAME
        self.max_macro_f1_drop = float(max_macro_f1_drop)
        self.max_production_versions = max(1, int(max_production_versions))
        self._hot_reload_callback = hot_reload_callback
        self._lock = threading.RLock()

    @staticmethod
    def generate_version_id(dataset_hash: str) -> str:
        ts = _utc_now().strftime("%Y%m%dT%H%M%SZ")
        short_ds = (dataset_hash or "00000000")[:8]
        nonce = uuid.uuid4().hex[:6]
        return f"v{ts}_{short_ds}_{nonce}"

    def _write_active_pointer(self, record: ModelVersionRecord) -> None:
        """Atomically update `active_production.json` using temp file + os.replace."""
        payload = {
            "version_id": record.version_id,
            "artifact_dir": record.artifact_dir,
            "joblib_path": record.joblib_path,
            "onnx_path": record.onnx_path,
            "gbr_onnx_path": record.gbr_onnx_path,
            "preprocessor_path": record.preprocessor_path,
            "validation_macro_f1": record.validation_macro_f1,
            "dataset_hash": record.dataset_hash,
            "updated_at": _utc_now_iso(),
        }
        tmp_path = self.registry_dir / f".{ACTIVE_POINTER_FILENAME}.{uuid.uuid4().hex}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp_path, self.active_pointer_path)

    def read_active_pointer(self) -> Optional[Dict[str, Any]]:
        if not self.active_pointer_path.is_file():
            return None
        try:
            with open(self.active_pointer_path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return None

    def save_candidate_artifacts(
        self,
        *,
        version_id: str,
        model_name: str,
        lgbm_model: Any,
        gbr_model: Any,
        feature_pipeline: Any,
        dataset_hash: str,
        training_rows: int,
        validation_rows: int,
        validation_metrics: Dict[str, Any],
        trigger_source: str,
        X_parity_sample: Optional[np.ndarray] = None,
        export_onnx: bool = True,
        actor: str = "retraining_pipeline",
        notes: Optional[str] = None,
    ) -> ModelVersionRecord:
        """
        Persist candidate model artifacts (Joblib bundle + optional ONNX graphs +
        compiled preprocessor spec) into an isolated version directory and register
        the version in `ModelRegistry` as `staging`.
        """
        ver_dir = self.versions_dir / version_id
        ver_dir.mkdir(parents=True, exist_ok=True)
        training_ts = _utc_now_iso()

        joblib_path = ver_dir / JOBLIB_BUNDLE_FILENAME
        bundle = {
            "version_id": version_id,
            "model_name": model_name,
            "lightgbm": lgbm_model,
            "gradient_boosting": gbr_model,
            "pipeline": feature_pipeline,
            "dataset_hash": dataset_hash,
            "training_timestamp": training_ts,
            "validation_metrics": validation_metrics,
        }
        joblib.dump(bundle, joblib_path, compress=3)

        onnx_path_str: Optional[str] = None
        gbr_onnx_path_str: Optional[str] = None
        spec_path_str: Optional[str] = None

        if export_onnx and feature_pipeline is not None and lgbm_model is not None:
            onnx_path_str, gbr_onnx_path_str, spec_path_str = self._export_onnx_for_version(
                ver_dir=ver_dir,
                lgbm_model=lgbm_model,
                gbr_model=gbr_model,
                feature_pipeline=feature_pipeline,
                validation_metrics=validation_metrics,
                X_parity_sample=X_parity_sample,
            )

        record = ModelVersionRecord(
            version_id=version_id,
            model_name=model_name,
            status="staging",
            artifact_dir=str(ver_dir),
            joblib_path=str(joblib_path),
            onnx_path=onnx_path_str,
            gbr_onnx_path=gbr_onnx_path_str,
            preprocessor_path=spec_path_str,
            training_timestamp=training_ts,
            dataset_hash=dataset_hash,
            training_rows=int(training_rows),
            validation_rows=int(validation_rows),
            validation_macro_f1=round(float(validation_metrics["macro_f1"]), 6),
            validation_rmse=round(float(validation_metrics.get("rmse", 0.0)), 6),
            validation_mae=round(float(validation_metrics.get("mae", 0.0)), 6),
            validation_r2=round(float(validation_metrics.get("r2", 0.0)), 6),
            metrics=dict(validation_metrics),
            trigger_source=trigger_source,
            promoted_at=None,
            artifacts_on_disk=True,
            notes=notes,
        )

        meta_path = ver_dir / VERSION_METADATA_FILENAME
        with open(meta_path, "w", encoding="utf-8") as fh:
            json.dump(record.to_dict(), fh, indent=2)

        self.registry.register_version(
            record,
            actor=actor,
            reason=f"Registered candidate {version_id} ({trigger_source}, Macro F1={record.validation_macro_f1:.4f})",
        )
        return record

    def _export_onnx_for_version(
        self,
        *,
        ver_dir: Path,
        lgbm_model: Any,
        gbr_model: Any,
        feature_pipeline: Any,
        validation_metrics: Dict[str, Any],
        X_parity_sample: Optional[np.ndarray] = None,
    ) -> tuple[str, str, str]:
        """Export LightGBM + GBR ONNX graphs and compiled NumPy preprocessor spec."""
        spec = extract_compiled_preprocessor_spec(feature_pipeline)
        n_features = int(spec["num_features"])

        lgbm_onnx_path = ver_dir / LIGHTGBM_ONNX_FILENAME
        lgbm_onnx = convert_lightgbm(
            lgbm_model,
            name="gridguard_lightgbm_failure_risk",
            initial_types=[("float_input", OnnxMlFloatTensorType([None, n_features]))],
            target_opset=15,
        )
        onnx.checker.check_model(lgbm_onnx)
        onnx.save_model(lgbm_onnx, str(lgbm_onnx_path))

        gbr_onnx_path = ver_dir / GBR_ONNX_FILENAME
        gbr_onnx = convert_sklearn(
            gbr_model,
            name="gridguard_gbr_failure_risk",
            initial_types=[("float_input", SklFloatTensorType([None, n_features]))],
            target_opset={"": 15, "ai.onnx.ml": 3},
        )
        onnx.checker.check_model(gbr_onnx)
        onnx.save_model(gbr_onnx, str(gbr_onnx_path))

        parity_reports: Dict[str, Any] = {}
        if X_parity_sample is not None and len(X_parity_sample) > 0:
            X_sample = np.ascontiguousarray(X_parity_sample[:300], dtype=np.float32)
            lgbm_p = verify_onnx_parity(
                lgbm_model,
                lgbm_onnx_path,
                X_sample,
                model_name="lightgbm",
                tolerance=DEFAULT_PARITY_TOLERANCE,
            )
            gbr_p = verify_onnx_parity(
                gbr_model,
                gbr_onnx_path,
                X_sample,
                model_name="gradient_boosting",
                tolerance=DEFAULT_PARITY_TOLERANCE,
            )
            parity_reports = {
                "lightgbm": asdict(lgbm_p),
                "gradient_boosting": asdict(gbr_p),
            }
            if not lgbm_p.passed or not gbr_p.passed:
                raise ValueError(
                    f"ONNX parity check failed: lgbm={lgbm_p.max_abs_diff:.2e}, gbr={gbr_p.max_abs_diff:.2e}"
                )

        spec["parity_reports"] = parity_reports
        spec["evaluation_metrics"] = validation_metrics
        spec_path = ver_dir / PREPROCESSOR_SPEC_FILENAME
        with open(spec_path, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, indent=2)

        return str(lgbm_onnx_path), str(gbr_onnx_path), str(spec_path)

    def _trigger_hot_reload(self, artifact_dir: str | Path) -> bool:
        if self._hot_reload_callback is None:
            return False
        target = Path(artifact_dir)
        if not (
            (target / LIGHTGBM_ONNX_FILENAME).is_file()
            and (target / GBR_ONNX_FILENAME).is_file()
            and (target / PREPROCESSOR_SPEC_FILENAME).is_file()
        ):
            return False
        try:
            self._hot_reload_callback(target)
            return True
        except Exception as exc:
            logger.warning("ONNX hot-reload callback failed for %s: %s", target, exc)
            return False

    # ------------------------------------------------------------------ #
    # Automated Rollback Guard & Promotion
    # ------------------------------------------------------------------ #
    def evaluate_and_promote(
        self,
        candidate_version_id: str,
        *,
        actor: str = "retraining_pipeline",
        reason: str = "Automated retraining promotion evaluation",
    ) -> PromotionDecision:
        """
        Enforce the Automated Rollback Guard:
        - Reject candidate if `candidate.validation_macro_f1 < prod.validation_macro_f1 - max_macro_f1_drop`
          (strictly: drop > 0.02).
        - Otherwise demote active production, promote candidate, update atomic pointer,
          hot-reload live ONNX predictor, and enforce last-3 production disk retention.
        """
        with self._lock:
            candidate = self.registry.get_version(candidate_version_id)
            if candidate is None:
                raise KeyError(f"Candidate model version '{candidate_version_id}' not found.")

            current_prod = self.registry.get_production_version()
            prod_f1 = current_prod.validation_macro_f1 if current_prod else None
            cand_f1 = candidate.validation_macro_f1
            f1_delta = round(cand_f1 - prod_f1, 6) if prod_f1 is not None else None

            # Rollback Guard check: reject if Macro F1 drops below production by > 0.02
            if prod_f1 is not None and (prod_f1 - cand_f1) > (self.max_macro_f1_drop + 1e-12):
                drop_amount = round(prod_f1 - cand_f1, 6)
                reject_reason = (
                    f"Automated Rollback Guard rejected {candidate_version_id}: "
                    f"validation Macro F1 dropped by {drop_amount:.4f} "
                    f"({cand_f1:.4f} vs production {prod_f1:.4f}, max allowed drop={self.max_macro_f1_drop:.2f})."
                )
                self.registry.update_version_status(
                    candidate_version_id,
                    status="rejected",
                    notes=reject_reason,
                )
                self.registry.record_transition(
                    transition_type="reject",
                    from_version_id=current_prod.version_id,
                    to_version_id=candidate_version_id,
                    actor=actor,
                    reason=reject_reason,
                    metrics_snapshot={
                        "candidate_macro_f1": cand_f1,
                        "production_macro_f1": prod_f1,
                        "f1_drop": drop_amount,
                        "max_allowed_f1_drop": self.max_macro_f1_drop,
                    },
                )
                logger.warning(reject_reason)
                return PromotionDecision(
                    candidate_version_id=candidate_version_id,
                    promoted=False,
                    rejected_by_guard=True,
                    previous_production_version_id=current_prod.version_id,
                    active_production_version_id=current_prod.version_id,
                    candidate_macro_f1=cand_f1,
                    production_macro_f1=prod_f1,
                    f1_delta=f1_delta,
                    max_allowed_f1_drop=self.max_macro_f1_drop,
                    reason=reject_reason,
                    pruned_versions=[],
                    hot_reloaded=False,
                )

            # Demote current production version if present
            prev_prod_id: Optional[str] = None
            if current_prod is not None and current_prod.version_id != candidate_version_id:
                prev_prod_id = current_prod.version_id
                self.registry.update_version_status(
                    prev_prod_id,
                    status="archived",
                    notes=f"Demoted upon promotion of {candidate_version_id}",
                )
                self.registry.record_transition(
                    transition_type="demote",
                    from_version_id=prev_prod_id,
                    to_version_id=candidate_version_id,
                    actor=actor,
                    reason=f"Superseded by promoted version {candidate_version_id}",
                    metrics_snapshot={
                        "demoted_macro_f1": prod_f1,
                        "replacement_macro_f1": cand_f1,
                        "f1_delta": f1_delta,
                    },
                )

            # Promote candidate to production
            promoted_ts = _utc_now_iso()
            promoted_rec = self.registry.update_version_status(
                candidate_version_id,
                status="production",
                promoted_at=promoted_ts,
                artifacts_on_disk=True,
                notes=reason,
            )
            assert promoted_rec is not None

            self.registry.record_transition(
                transition_type="promote",
                from_version_id=prev_prod_id,
                to_version_id=candidate_version_id,
                actor=actor,
                reason=reason,
                metrics_snapshot={
                    "candidate_macro_f1": cand_f1,
                    "previous_production_macro_f1": prod_f1,
                    "f1_delta": f1_delta,
                    "validation_rmse": promoted_rec.validation_rmse,
                    "validation_r2": promoted_rec.validation_r2,
                    "dataset_hash": promoted_rec.dataset_hash,
                },
            )

            self._write_active_pointer(promoted_rec)
            hot_reloaded = self._trigger_hot_reload(promoted_rec.artifact_dir)
            pruned = self.prune_old_production_versions()

            return PromotionDecision(
                candidate_version_id=candidate_version_id,
                promoted=True,
                rejected_by_guard=False,
                previous_production_version_id=prev_prod_id,
                active_production_version_id=candidate_version_id,
                candidate_macro_f1=cand_f1,
                production_macro_f1=prod_f1,
                f1_delta=f1_delta,
                max_allowed_f1_drop=self.max_macro_f1_drop,
                reason=(
                    f"Promoted {candidate_version_id} to production "
                    f"(Macro F1={cand_f1:.4f}"
                    + (f", delta={f1_delta:+.4f}" if f1_delta is not None else "")
                    + ")."
                ),
                pruned_versions=pruned,
                hot_reloaded=hot_reloaded,
            )

    # ------------------------------------------------------------------ #
    # Last-3 Production Retention & Instant Rollback
    # ------------------------------------------------------------------ #
    def get_retained_production_versions(self) -> List[ModelVersionRecord]:
        """Return retained on-disk production versions (newest promoted first)."""
        promoted = self.registry.list_promoted_history(on_disk_only=True)
        return [rec for rec in promoted if Path(rec.artifact_dir).is_dir()]

    def prune_old_production_versions(self) -> List[str]:
        """
        Maintain strictly the last `max_production_versions` (default 3) promoted
        production versions on disk for instant rollback; remove older version
        artifact directories while preserving SQLite metadata and audit trail.
        """
        with self._lock:
            promoted_on_disk = self.registry.list_promoted_history(on_disk_only=True)
            to_prune = promoted_on_disk[self.max_production_versions :]
            pruned_ids: List[str] = []
            for rec in to_prune:
                if rec.status == "production":
                    continue
                art_path = Path(rec.artifact_dir)
                if art_path.is_dir():
                    shutil.rmtree(art_path, ignore_errors=True)
                self.registry.mark_artifacts_pruned(rec.version_id)
                pruned_ids.append(rec.version_id)
                logger.info(
                    "Pruned archived production artifacts beyond retention (%d): %s",
                    self.max_production_versions,
                    rec.version_id,
                )
            return pruned_ids

    def rollback(
        self,
        target_version_id: Optional[str] = None,
        *,
        actor: str = "operator",
        reason: str = "Instant rollback to previous retained production version",
    ) -> RollbackResult:
        """
        Instantly roll back production to a retained on-disk production version
        (defaults to the immediately previous production version), hot-swapping
        ONNX Runtime and logging immutable `demote` + `rollback` audit events.
        """
        with self._lock:
            current_prod = self.registry.get_production_version()
            if current_prod is None:
                raise ValueError("No active production model version exists to roll back from.")

            retained = self.get_retained_production_versions()
            candidates = [r for r in retained if r.version_id != current_prod.version_id]

            if target_version_id is not None:
                matches = [r for r in candidates if r.version_id == target_version_id]
                if not matches:
                    raise ValueError(
                        f"Target version '{target_version_id}' is not available among "
                        f"retained on-disk production versions: {[r.version_id for r in candidates]}."
                    )
                target = matches[0]
            else:
                if not candidates:
                    raise ValueError(
                        "No previous production model version is retained on disk for rollback."
                    )
                target = candidates[0]

            # Demote current active production version
            self.registry.update_version_status(
                current_prod.version_id,
                status="rolled_back",
                notes=f"Rolled back to {target.version_id}: {reason}",
            )
            self.registry.record_transition(
                transition_type="demote",
                from_version_id=current_prod.version_id,
                to_version_id=target.version_id,
                actor=actor,
                reason=f"Demoted during rollback to {target.version_id}: {reason}",
                metrics_snapshot={
                    "demoted_macro_f1": current_prod.validation_macro_f1,
                    "restored_macro_f1": target.validation_macro_f1,
                },
            )

            # Restore target version to production
            restored = self.registry.update_version_status(
                target.version_id,
                status="production",
                promoted_at=_utc_now_iso(),
                artifacts_on_disk=True,
                notes=f"Restored via rollback from {current_prod.version_id}: {reason}",
            )
            assert restored is not None

            self.registry.record_transition(
                transition_type="rollback",
                from_version_id=current_prod.version_id,
                to_version_id=target.version_id,
                actor=actor,
                reason=reason,
                metrics_snapshot={
                    "from_macro_f1": current_prod.validation_macro_f1,
                    "to_macro_f1": restored.validation_macro_f1,
                    "dataset_hash": restored.dataset_hash,
                },
            )

            self._write_active_pointer(restored)
            hot_reloaded = self._trigger_hot_reload(restored.artifact_dir)
            retained_ids = [r.version_id for r in self.get_retained_production_versions()]

            return RollbackResult(
                rolled_back=True,
                from_version_id=current_prod.version_id,
                to_version_id=restored.version_id,
                reason=reason,
                hot_reloaded=hot_reloaded,
                retained_versions_on_disk=retained_ids,
            )
