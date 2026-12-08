"""
GridGuard AI - Document Provenance Tracker & OEM Page Index Registry (Sprint 4)
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Maintains an authoritative O(1) lookup registry mapping every ingested OEM manual
(`manual_id` / `filename`) to its valid 1-based physical page indexes and optional
page text digests, preventing any hallucinated page numbers or document names.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from pydantic import BaseModel, Field

from .citation_formatter import ProvenanceValidationError, validate_provenance


class DocumentIndexEntry(BaseModel):
    """Authoritative OEM manual page index registered with ProvenanceTracker."""

    manual_id: str
    filename: str
    manufacturer: str = "Unknown"
    asset_type: str = "electrical_equipment"
    total_pages: int = Field(..., ge=1)
    valid_pages: Set[int] = Field(default_factory=set)
    page_texts: Dict[int, str] = Field(default_factory=dict)

    @property
    def page_count(self) -> int:
        return len(self.valid_pages) if self.valid_pages else self.total_pages


class ProvenanceRecord(BaseModel):
    """Verified provenance audit record for a single retrieved citation."""

    filename: str
    manual_id: str
    manufacturer: str
    asset_type: str
    page_num: int
    excerpt_snippet: str
    similarity_score: float = Field(..., ge=0.0, le=1.0)
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    verified: bool
    verification_reason: str


class QueryProvenanceAudit(BaseModel):
    """Lightweight per-query provenance tracking entry."""

    query: str
    verified_count: int
    rejected_count: int
    max_similarity: float
    extraction_ms: float
    is_grounded: bool
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def _normalize_key(value: str) -> str:
    return value.strip().lower()


def _normalize_whitespace(text: str) -> str:
    return " ".join((text or "").lower().split())


class ProvenanceTracker:
    """
    Authoritative OEM document page index & provenance verification tracker.

    Supports registering page indexes from:
      - Ingested ChromaDB `VectorStoreManager` collections
      - `ParsedManual` objects (from `PDFManualParser`)
      - Explicit unit-test / catalog page ranges
    """

    def __init__(self, verify_excerpt_in_page: bool = False) -> None:
        self._lock = threading.RLock()
        self._by_filename: Dict[str, DocumentIndexEntry] = {}
        self._by_manual_id: Dict[str, DocumentIndexEntry] = {}
        self._audit_log: List[QueryProvenanceAudit] = []
        self.verify_excerpt_in_page = verify_excerpt_in_page

    def clear(self) -> None:
        """Reset all registered manual page indexes and audit history."""
        with self._lock:
            self._by_filename.clear()
            self._by_manual_id.clear()
            self._audit_log.clear()

    def register_manual(
        self,
        manual_id: str,
        filename: str,
        valid_pages: Optional[Iterable[int]] = None,
        total_pages: Optional[int] = None,
        manufacturer: str = "Unknown",
        asset_type: str = "electrical_equipment",
        page_texts: Optional[Dict[int, str]] = None,
    ) -> DocumentIndexEntry:
        """Register or merge an OEM manual's authoritative page index."""
        clean_id = str(manual_id or "").strip()
        clean_file = str(filename or "").strip()
        if not clean_id or not clean_file:
            raise ProvenanceValidationError("Both 'manual_id' and 'filename' are required.")

        pages_set: Set[int] = set()
        if valid_pages is not None:
            for p in valid_pages:
                p_int = int(p)
                if p_int >= 1:
                    pages_set.add(p_int)

        if not pages_set and total_pages is not None:
            if int(total_pages) < 1:
                raise ProvenanceValidationError("'total_pages' must be >= 1.")
            pages_set = set(range(1, int(total_pages) + 1))

        if not pages_set:
            raise ProvenanceValidationError(
                f"Cannot register '{clean_file}' with empty valid_pages and no total_pages."
            )

        inferred_total = max(int(total_pages or 0), max(pages_set))
        normalized_texts: Dict[int, str] = {}
        if page_texts:
            for pg, txt in page_texts.items():
                normalized_texts[int(pg)] = _normalize_whitespace(txt)

        with self._lock:
            existing = self._by_filename.get(_normalize_key(clean_file))
            if existing is not None:
                merged_pages = existing.valid_pages | pages_set
                merged_total = max(existing.total_pages, inferred_total)
                merged_texts = dict(existing.page_texts)
                merged_texts.update(normalized_texts)
                entry = DocumentIndexEntry(
                    manual_id=clean_id,
                    filename=clean_file,
                    manufacturer=manufacturer or existing.manufacturer,
                    asset_type=asset_type or existing.asset_type,
                    total_pages=merged_total,
                    valid_pages=merged_pages,
                    page_texts=merged_texts,
                )
            else:
                entry = DocumentIndexEntry(
                    manual_id=clean_id,
                    filename=clean_file,
                    manufacturer=manufacturer or "Unknown",
                    asset_type=asset_type or "electrical_equipment",
                    total_pages=inferred_total,
                    valid_pages=pages_set,
                    page_texts=normalized_texts,
                )

            self._by_filename[_normalize_key(clean_file)] = entry
            self._by_manual_id[_normalize_key(clean_id)] = entry
            return entry

    def register_from_parsed_manual(self, parsed_manual: Any) -> DocumentIndexEntry:
        """Register page index directly from a `ParsedManual` instance."""
        pages = [int(p.page_num) for p in getattr(parsed_manual, "pages", [])]
        page_texts = {
            int(p.page_num): str(getattr(p, "text", "") or "")
            for p in getattr(parsed_manual, "pages", [])
        }
        return self.register_manual(
            manual_id=parsed_manual.manual_id,
            filename=parsed_manual.filename,
            valid_pages=pages or None,
            total_pages=getattr(parsed_manual, "total_pages", len(pages) or 1),
            manufacturer=getattr(parsed_manual, "manufacturer", "Unknown"),
            asset_type=getattr(parsed_manual, "asset_type", "electrical_equipment"),
            page_texts=page_texts,
        )

    def register_from_vector_store(
        self,
        vector_store: Any,
        include_page_texts: bool = True,
    ) -> int:
        """
        Scan an initialized `VectorStoreManager` (ChromaDB collection) and build
        authoritative page indexes for all indexed OEM manuals.
        """
        if vector_store is None or getattr(vector_store, "collection", None) is None:
            return 0
        if vector_store.count() == 0:
            return 0

        include_fields = ["metadatas", "documents"] if include_page_texts else ["metadatas"]
        stored = vector_store.collection.get(include=include_fields)
        metadatas = stored.get("metadatas") or []
        documents = stored.get("documents") or []

        grouped: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for idx, meta in enumerate(metadatas):
            if not isinstance(meta, dict):
                continue
            try:
                prov = validate_provenance(meta)
            except ProvenanceValidationError:
                continue

            key = (prov["manual_id"], prov["filename"])
            bucket = grouped.setdefault(
                key,
                {
                    "manual_id": prov["manual_id"],
                    "filename": prov["filename"],
                    "manufacturer": prov["manufacturer"],
                    "asset_type": prov["asset_type"],
                    "pages": set(),
                    "page_texts": {},
                },
            )
            pg = prov["page_num"]
            bucket["pages"].add(pg)
            if include_page_texts and idx < len(documents) and documents[idx]:
                prev = bucket["page_texts"].get(pg, "")
                bucket["page_texts"][pg] = f"{prev} {documents[idx]}".strip()

        for info in grouped.values():
            self.register_manual(
                manual_id=info["manual_id"],
                filename=info["filename"],
                valid_pages=info["pages"],
                total_pages=max(info["pages"]),
                manufacturer=info["manufacturer"],
                asset_type=info["asset_type"],
                page_texts=info["page_texts"] if include_page_texts else None,
            )
        return len(grouped)

    def register_from_catalog(
        self,
        catalog_path: Optional[str | Path] = None,
        default_pages_per_manual: int = 100,
    ) -> int:
        """
        Register known OEM manuals from `oem_catalog.json` when only catalog
        metadata is needed (e.g. benchmark entries not yet parsed from PDF).
        Does NOT overwrite already-registered real page indexes.
        """
        path = Path(catalog_path) if catalog_path else (
            Path(__file__).resolve().parents[2] / "data" / "manuals" / "oem_catalog.json"
        )
        if not path.exists():
            return 0

        data = json.loads(path.read_text(encoding="utf-8"))
        count = 0
        for oem in data.get("oems", []):
            file_name = str(oem.get("file_name") or "").strip()
            manual_id = str(oem.get("manual_id") or "").strip()
            if not file_name or not manual_id:
                continue
            if self.get_entry(filename=file_name, manual_id=manual_id) is not None:
                continue

            cited_pages = {
                int(sec["citation_page"])
                for sec in oem.get("troubleshooting_sections", [])
                if "citation_page" in sec and int(sec["citation_page"]) >= 1
            }
            max_pages = max(default_pages_per_manual, max(cited_pages, default=1))
            self.register_manual(
                manual_id=manual_id,
                filename=file_name,
                valid_pages=range(1, max_pages + 1),
                total_pages=max_pages,
                manufacturer=str(oem.get("oem") or "Unknown"),
                asset_type=str(oem.get("equipment_type") or "electrical_equipment"),
            )
            count += 1
        return count

    def get_entry(
        self,
        filename: Optional[str] = None,
        manual_id: Optional[str] = None,
    ) -> Optional[DocumentIndexEntry]:
        """Look up a registered document entry by filename or manual_id in O(1)."""
        with self._lock:
            if filename:
                entry = self._by_filename.get(_normalize_key(filename))
                if entry is not None:
                    return entry
            if manual_id:
                return self._by_manual_id.get(_normalize_key(manual_id))
            return None

    def list_manuals(self) -> List[DocumentIndexEntry]:
        """Return all registered OEM manual index entries."""
        with self._lock:
            return list(self._by_filename.values())

    def is_empty(self) -> bool:
        with self._lock:
            return len(self._by_filename) == 0

    def verify_page(
        self,
        filename: Optional[str],
        page_num: Any,
        manual_id: Optional[str] = None,
        excerpt: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """
        Verify whether `(filename / manual_id, page_num)` strictly exists in the
        authoritative OEM page index.
        """
        if isinstance(page_num, bool) or (
            isinstance(page_num, float) and not page_num.is_integer()
        ):
            return False, f"Non-integral page number rejected: {page_num!r}"

        try:
            page_int = int(page_num)
        except (TypeError, ValueError):
            return False, f"Invalid page number: {page_num!r}"

        if page_int < 1:
            return False, f"Page number must be >= 1, got {page_int}"

        entry = self.get_entry(filename=filename, manual_id=manual_id)
        if entry is None:
            return (
                False,
                f"Unknown or unregistered OEM document: filename={filename!r}, manual_id={manual_id!r}",
            )

        if filename and _normalize_key(filename) != _normalize_key(entry.filename):
            return (
                False,
                f"Document filename mismatch: got {filename!r}, expected {entry.filename!r}",
            )

        if page_int > entry.total_pages or page_int not in entry.valid_pages:
            return (
                False,
                f"Page {page_int} does not exist in {entry.filename} (valid 1..{entry.total_pages})",
            )

        if self.verify_excerpt_in_page and excerpt and page_int in entry.page_texts:
            stored_page = entry.page_texts[page_int]
            probe = _normalize_whitespace(excerpt)[:64]
            if probe and probe not in stored_page:
                # Fallback to significant keyword overlap if whitespace/formatting differs
                words = [w for w in probe.split() if len(w) >= 4]
                if words and sum(1 for w in words if w in stored_page) < max(1, len(words) // 2):
                    return (
                        False,
                        f"Excerpt text mismatch for {entry.filename} Page {page_int}",
                    )

        return True, "verified"

    def build_provenance_record(
        self,
        filename: str,
        manual_id: str,
        manufacturer: str,
        asset_type: str,
        page_num: int,
        excerpt_snippet: str,
        similarity_score: float,
        confidence_score: float,
    ) -> ProvenanceRecord:
        """Validate against registered OEM indexes and build an audit ProvenanceRecord."""
        ok, reason = self.verify_page(
            filename=filename,
            page_num=page_num,
            manual_id=manual_id,
            excerpt=excerpt_snippet,
        )
        return ProvenanceRecord(
            filename=filename,
            manual_id=manual_id,
            manufacturer=manufacturer,
            asset_type=asset_type,
            page_num=int(page_num) if ok else max(1, int(page_num or 1)),
            excerpt_snippet=excerpt_snippet,
            similarity_score=round(max(0.0, min(1.0, float(similarity_score))), 4),
            confidence_score=round(max(0.0, min(1.0, float(confidence_score))), 4),
            verified=ok,
            verification_reason=reason,
        )

    def track_query_audit(
        self,
        query: str,
        verified_count: int,
        rejected_count: int,
        max_similarity: float,
        extraction_ms: float,
        is_grounded: bool,
    ) -> None:
        """Append per-query verification metrics to the in-memory audit buffer."""
        with self._lock:
            self._audit_log.append(
                QueryProvenanceAudit(
                    query=query,
                    verified_count=verified_count,
                    rejected_count=rejected_count,
                    max_similarity=round(float(max_similarity), 4),
                    extraction_ms=round(float(extraction_ms), 4),
                    is_grounded=is_grounded,
                )
            )
            if len(self._audit_log) > 1000:
                self._audit_log = self._audit_log[-500:]

    def get_audit_summary(self) -> Dict[str, Any]:
        """Compute aggregate provenance precision & latency stats across tracked queries."""
        with self._lock:
            total = len(self._audit_log)
            if total == 0:
                return {
                    "queries_tracked": 0,
                    "registered_manuals": len(self._by_filename),
                    "total_verified_citations": 0,
                    "total_rejected_citations": 0,
                    "mean_extraction_ms": 0.0,
                    "grounded_rate": 0.0,
                }
            verified_total = sum(a.verified_count for a in self._audit_log)
            rejected_total = sum(a.rejected_count for a in self._audit_log)
            mean_ms = sum(a.extraction_ms for a in self._audit_log) / total
            grounded = sum(1 for a in self._audit_log if a.is_grounded)
            return {
                "queries_tracked": total,
                "registered_manuals": len(self._by_filename),
                "total_verified_citations": verified_total,
                "total_rejected_citations": rejected_total,
                "mean_extraction_ms": round(mean_ms, 4),
                "grounded_rate": round(grounded / total, 4),
            }
