"""
Persistent SQLite Registry for RAG Manual Ingestion Jobs & Manual Health State.

Tracks explicit lifecycle states:
  queued -> parsing -> chunking -> embedding -> indexed | failed(reason)
and stores per-manual page counts, chunk counts, embedded chunk counts,
low-text/OCR pages, batch resume pointer, duration, and last error.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .metadata_normalizer import normalize_asset_category, normalize_manufacturer


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class IngestionRegistry:
    """Thread-safe SQLite store for observable RAG manual ingestion and health checks."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ingestion_jobs (
                    job_id TEXT PRIMARY KEY,
                    manual_id TEXT NOT NULL,
                    document_name TEXT NOT NULL,
                    manufacturer TEXT NOT NULL,
                    form_manufacturer TEXT,
                    content_manufacturer TEXT,
                    asset_category TEXT NOT NULL,
                    revision TEXT,
                    state TEXT NOT NULL,
                    total_pages INTEGER NOT NULL DEFAULT 0,
                    pages_processed INTEGER NOT NULL DEFAULT 0,
                    low_text_pages_json TEXT NOT NULL DEFAULT '[]',
                    ocr_pages_json TEXT NOT NULL DEFAULT '[]',
                    total_chunks INTEGER NOT NULL DEFAULT 0,
                    embedded_chunks INTEGER NOT NULL DEFAULT 0,
                    images_extracted INTEGER NOT NULL DEFAULT 0,
                    tables_extracted INTEGER NOT NULL DEFAULT 0,
                    last_completed_batch INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    duration_ms REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS manual_records (
                    manual_id TEXT PRIMARY KEY,
                    document_name TEXT NOT NULL,
                    manufacturer TEXT NOT NULL,
                    form_manufacturer TEXT,
                    content_manufacturer TEXT,
                    asset_category TEXT NOT NULL,
                    revision TEXT,
                    status TEXT NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    embedded_chunk_count INTEGER NOT NULL DEFAULT 0,
                    low_text_pages_count INTEGER NOT NULL DEFAULT 0,
                    low_text_pages_json TEXT NOT NULL DEFAULT '[]',
                    images_extracted INTEGER NOT NULL DEFAULT 0,
                    tables_extracted INTEGER NOT NULL DEFAULT 0,
                    last_job_id TEXT,
                    last_error TEXT,
                    duration_ms REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def create_job(
        self,
        *,
        manual_id: str,
        document_name: str,
        manufacturer: str,
        asset_category: str,
        revision: Optional[str] = None,
        job_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        jid = job_id or f"ING-{uuid.uuid4().hex[:12].upper()}"
        now = _utc_now_iso()
        norm_mfr = normalize_manufacturer(manufacturer) or manufacturer.strip()
        norm_cat = normalize_asset_category(asset_category) or asset_category.strip().lower()
        clean_mid = manual_id.strip()

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO ingestion_jobs (
                    job_id, manual_id, document_name, manufacturer, form_manufacturer,
                    asset_category, revision, state, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (jid, clean_mid, document_name, norm_mfr, manufacturer.strip(), norm_cat, revision, now, now),
            )
            self._conn.execute(
                """
                INSERT INTO manual_records (
                    manual_id, document_name, manufacturer, form_manufacturer,
                    asset_category, revision, status, last_job_id, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, NULL, ?, ?)
                ON CONFLICT(manual_id) DO UPDATE SET
                    document_name=excluded.document_name,
                    manufacturer=excluded.manufacturer,
                    form_manufacturer=excluded.form_manufacturer,
                    asset_category=excluded.asset_category,
                    revision=excluded.revision,
                    status='queued',
                    last_job_id=excluded.last_job_id,
                    last_error=NULL,
                    updated_at=excluded.updated_at
                """,
                (clean_mid, document_name, norm_mfr, manufacturer.strip(), norm_cat, revision, jid, now, now),
            )
            self._conn.commit()
        return self.get_job(jid)  # type: ignore[return-value]

    def update_job(self, job_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        now = _utc_now_iso()
        allowed = {
            "manufacturer",
            "content_manufacturer",
            "asset_category",
            "state",
            "total_pages",
            "pages_processed",
            "low_text_pages_json",
            "ocr_pages_json",
            "total_chunks",
            "embedded_chunks",
            "images_extracted",
            "tables_extracted",
            "last_completed_batch",
            "error_message",
            "duration_ms",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        updates["updated_at"] = now

        with self._lock:
            set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
            self._conn.execute(
                f"UPDATE ingestion_jobs SET {set_clause} WHERE job_id = ?",
                [*updates.values(), job_id],
            )
            job = self._conn.execute(
                "SELECT * FROM ingestion_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if job is not None:
                low_pages = json.loads(job["low_text_pages_json"] or "[]")
                self._conn.execute(
                    """
                    UPDATE manual_records SET
                        manufacturer = ?,
                        content_manufacturer = ?,
                        asset_category = ?,
                        status = ?,
                        page_count = ?,
                        chunk_count = ?,
                        embedded_chunk_count = ?,
                        low_text_pages_count = ?,
                        low_text_pages_json = ?,
                        images_extracted = ?,
                        tables_extracted = ?,
                        last_job_id = ?,
                        last_error = ?,
                        duration_ms = ?,
                        updated_at = ?
                    WHERE manual_id = ?
                    """,
                    (
                        job["manufacturer"],
                        job["content_manufacturer"],
                        job["asset_category"],
                        job["state"],
                        job["total_pages"],
                        job["total_chunks"],
                        job["embedded_chunks"],
                        len(low_pages),
                        job["low_text_pages_json"],
                        job["images_extracted"],
                        job["tables_extracted"],
                        job_id,
                        job["error_message"],
                        job["duration_ms"],
                        now,
                        job["manual_id"],
                    ),
                )
            self._conn.commit()
        return self.get_job(job_id)

    def _row_to_job(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["low_text_pages"] = json.loads(d.pop("low_text_pages_json", "[]") or "[]")
        d["ocr_pages"] = json.loads(d.pop("ocr_pages_json", "[]") or "[]")
        return d

    def _row_to_manual(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["low_text_pages"] = json.loads(d.pop("low_text_pages_json", "[]") or "[]")
        return d

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM ingestion_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return self._row_to_job(row) if row else None

    def get_manual(self, manual_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM manual_records WHERE manual_id = ?", (manual_id.strip(),)
            ).fetchone()
        return self._row_to_manual(row) if row else None

    def list_manuals(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM manual_records ORDER BY updated_at DESC"
            ).fetchall()
        return [self._row_to_manual(r) for r in rows]

    def list_jobs(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ingestion_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def delete_manual(self, manual_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM manual_records WHERE manual_id = ?", (manual_id.strip(),))
            self._conn.commit()

    def sync_from_vector_store(self, vstore: Any) -> int:
        """
        Reconciles existing ChromaDB collections with the SQLite manual registry
        so previously indexed manuals appear with accurate chunk/embedding counts
        and normalized metadata.
        """
        if vstore.count() == 0:
            return 0
        stored = vstore.collection.get(include=["metadatas"])
        metas = stored.get("metadatas") or []
        grouped: Dict[str, Dict[str, Any]] = {}
        for m in metas:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("manual_id") or "").strip()
            if not mid:
                continue
            bucket = grouped.setdefault(
                mid,
                {
                    "manual_id": mid,
                    "document_name": str(m.get("document_name") or m.get("filename") or f"{mid}.pdf"),
                    "manufacturer": normalize_manufacturer(
                        m.get("content_manufacturer") or m.get("manufacturer") or "Unknown"
                    ),
                    "content_manufacturer": normalize_manufacturer(m.get("content_manufacturer")) or None,
                    "asset_category": normalize_asset_category(m.get("asset_type") or "electrical_equipment"),
                    "pages": set(),
                    "chunks": 0,
                },
            )
            bucket["chunks"] += 1
            if m.get("page_num") is not None:
                try:
                    bucket["pages"].add(int(m["page_num"]))
                except (TypeError, ValueError):
                    pass

        now = _utc_now_iso()
        with self._lock:
            for mid, info in grouped.items():
                existing = self._conn.execute(
                    "SELECT status, chunk_count FROM manual_records WHERE manual_id = ?", (mid,)
                ).fetchone()
                if existing is None:
                    self._conn.execute(
                        """
                        INSERT INTO manual_records (
                            manual_id, document_name, manufacturer, content_manufacturer,
                            asset_category, status, page_count, chunk_count,
                            embedded_chunk_count, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 'indexed', ?, ?, ?, ?, ?)
                        """,
                        (
                            mid,
                            info["document_name"],
                            info["manufacturer"],
                            info["content_manufacturer"],
                            info["asset_category"],
                            len(info["pages"]),
                            info["chunks"],
                            info["chunks"],
                            now,
                            now,
                        ),
                    )
                elif existing["status"] == "indexed" and existing["chunk_count"] != info["chunks"]:
                    self._conn.execute(
                        """
                        UPDATE manual_records
                        SET chunk_count = ?, embedded_chunk_count = ?, page_count = ?, updated_at = ?
                        WHERE manual_id = ?
                        """,
                        (info["chunks"], info["chunks"], len(info["pages"]), now, mid),
                    )
            self._conn.commit()
        return len(grouped)
