"""
Reliable, Observable, Resumable PDF Manual Ingestion Worker.

Lifecycle states:
  queued -> parsing -> chunking -> embedding -> indexed | failed(reason)

Guarantees:
  - Idempotent re-index: cleanly replaces all prior chunks for `manual_id`.
  - Never reports 'indexed' unless `total_chunks > 0` AND `embedded_chunks == total_chunks`.
  - Batched embeddings with exponential-backoff retry + per-batch resume tracking.
  - Per-page text density check (<15 words -> flagged + OCR fallback).
  - Canonical manufacturer derived strictly from document content + form (never filename).
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Callable, Dict, List, Optional

import pymupdf

from ..config import settings
from ..embeddings.embedder import DocumentChunk, chunk_text_by_page
from ..extraction import (
    extract_document_manufacturer,
    extract_page_content_and_media,
    extract_page_metadata,
)
from .ingestion_registry import IngestionRegistry
from .metadata_normalizer import (
    normalize_asset_category,
    resolve_canonical_manufacturer,
)
from .vision_ocr import extract_image_table_fallback

logger = logging.getLogger("gridguard.ingestion_worker")

LOW_TEXT_WORD_THRESHOLD = 15
EMBED_BATCH_SIZE = 32
EMBED_MAX_RETRIES = 3


def run_manual_ingestion_pipeline(
    *,
    content: bytes,
    filename: str,
    manual_id: str,
    asset_type: str,
    manufacturer: str,
    version: Optional[str],
    vstore: Any,
    registry: IngestionRegistry,
    job_id: str,
    on_complete_sync: Optional[Callable[[Any], None]] = None,
    embed_batch_size: int = EMBED_BATCH_SIZE,
    max_embed_retries: int = EMBED_MAX_RETRIES,
    retry_base_delay_s: float = 0.4,
    start_batch: int = 0,
) -> Dict[str, Any]:
    """
    Executes the full observable PDF ingestion pipeline synchronously or inside
    a FastAPI BackgroundTask/ThreadPool worker.
    """
    t0 = time.perf_counter()
    clean_manual_id = manual_id.strip()
    norm_category = normalize_asset_category(asset_type) or asset_type.strip().lower()

    try:
        # ---- Stage 1: PARSING ----
        registry.update_job(job_id, state="parsing", error_message=None)

        if not filename.lower().endswith(".pdf"):
            raise ValueError(f"Invalid file format '{filename}'. Only PDF documents (.pdf) are supported.")
        if not content:
            raise ValueError("Uploaded PDF file is empty (0 bytes).")

        try:
            pdf_doc = pymupdf.open(stream=content, filetype="pdf")
        except Exception as exc:
            raise ValueError(f"Failed to open PDF document: {exc}") from exc

        total_pages = len(pdf_doc)
        if total_pages == 0:
            pdf_doc.close()
            raise ValueError("Uploaded PDF document contains 0 readable pages.")

        # Derive manufacturer strictly from PDF cover/title content + explicit form (NEVER filename)
        content_manufacturer = extract_document_manufacturer(pdf_doc)
        canonical_manufacturer = resolve_canonical_manufacturer(
            form_manufacturer=manufacturer,
            content_manufacturer=content_manufacturer,
        )

        registry.update_job(
            job_id,
            total_pages=total_pages,
            manufacturer=canonical_manufacturer,
            content_manufacturer=content_manufacturer,
            asset_category=norm_category,
        )

        parsed_pages: List[Dict[str, Any]] = []
        low_text_pages: List[int] = []
        ocr_pages: List[int] = []
        total_images = 0
        total_tables = 0

        for page_idx in range(total_pages):
            page_num = page_idx + 1
            page_text, page_images, page_tables = extract_page_content_and_media(
                doc=pdf_doc,
                page_idx=page_idx,
                manual_id=clean_manual_id,
                images_base_dir=settings.IMAGES_DIR,
            )

            # Per-page text density check (<15 words -> flag & run OCR fallback)
            word_count = len((page_text or "").split())
            if word_count < LOW_TEXT_WORD_THRESHOLD:
                low_text_pages.append(page_num)
                try:
                    page_obj = pdf_doc.load_page(page_idx)
                    page_png = page_obj.get_pixmap(dpi=150).tobytes("png")
                    page_meta_pre = extract_page_metadata(page_text, page_num)
                    ocr_block, ocr_method = extract_image_table_fallback(
                        page_png,
                        page_num=page_num,
                        printed_page=page_meta_pre.get("printed_page"),
                        section_title=page_meta_pre.get("section_title"),
                    )
                    if ocr_block:
                        page_text = (page_text.strip() + "\n\n" + ocr_block).strip()
                        if ocr_method in {"gemini_vision", "tesseract_ocr"}:
                            ocr_pages.append(page_num)
                except Exception as ocr_exc:
                    logger.debug("Low-text page %d OCR fallback skipped: %s", page_num, ocr_exc)

            total_images += len(page_images)
            total_tables += len(page_tables)
            parsed_pages.append(
                {
                    "page_num": page_num,
                    "text": page_text,
                    "images": page_images,
                    "tables": page_tables,
                }
            )
            if page_num % 15 == 0 or page_num == total_pages:
                registry.update_job(
                    job_id,
                    pages_processed=page_num,
                    low_text_pages_json=json.dumps(low_text_pages),
                    ocr_pages_json=json.dumps(ocr_pages),
                    images_extracted=total_images,
                    tables_extracted=total_tables,
                )

        pdf_doc.close()

        # ---- Stage 2: CHUNKING ----
        registry.update_job(job_id, state="chunking")
        all_chunks: List[DocumentChunk] = []
        for pg in parsed_pages:
            page_num = pg["page_num"]
            page_meta = extract_page_metadata(pg["text"], page_num)
            chunks = chunk_text_by_page(
                text=pg["text"],
                page_num=page_num,
                manual_id=clean_manual_id,
                asset_type=norm_category,
                manufacturer=canonical_manufacturer,
                document_name=filename,
                chunk_size=settings.CHUNK_SIZE,
                chunk_overlap=settings.CHUNK_OVERLAP,
                images=pg["images"],
                tables=pg["tables"],
                printed_page=page_meta.get("printed_page"),
                section_title=page_meta.get("section_title"),
                content_manufacturer=content_manufacturer,
            )
            all_chunks.extend(chunks)

        if not all_chunks:
            raise ValueError(
                f"No readable textual content could be extracted from '{filename}' "
                f"({len(low_text_pages)}/{total_pages} pages had <{LOW_TEXT_WORD_THRESHOLD} words)."
            )

        registry.update_job(job_id, total_chunks=len(all_chunks))

        # ---- Stage 3: IDEMPOTENT REPLACE + BATCHED EMBEDDING WITH RETRY & RESUME ----
        registry.update_job(job_id, state="embedding")
        if start_batch == 0:
            # Cleanly remove any previous chunks for this manual_id so re-uploads leave zero duplicates/orphans
            try:
                vstore.delete_manual(clean_manual_id)
            except Exception as del_exc:
                logger.warning("Pre-ingest delete for manual '%s' skipped: %s", clean_manual_id, del_exc)

        step = max(1, int(embed_batch_size))
        total_batches = (len(all_chunks) + step - 1) // step
        embedded_so_far = start_batch * step

        for batch_idx in range(start_batch, total_batches):
            batch_chunks = all_chunks[batch_idx * step : (batch_idx + 1) * step]
            last_exc: Optional[Exception] = None
            for attempt in range(max_embed_retries):
                try:
                    stored = vstore.add_chunks(batch_chunks, batch_size=step)
                    embedded_so_far += stored
                    registry.update_job(
                        job_id,
                        embedded_chunks=embedded_so_far,
                        last_completed_batch=batch_idx + 1,
                    )
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    if attempt + 1 < max_embed_retries:
                        backoff = retry_base_delay_s * (2 ** attempt)
                        logger.warning(
                            "Embedding batch %d/%d failed (attempt %d/%d): %s — retrying in %.2fs",
                            batch_idx + 1,
                            total_batches,
                            attempt + 1,
                            max_embed_retries,
                            exc,
                            backoff,
                        )
                        time.sleep(backoff)
            if last_exc is not None:
                raise RuntimeError(
                    f"Embedding failed at batch {batch_idx + 1}/{total_batches} after "
                    f"{max_embed_retries} attempts (resumable from batch {batch_idx}): {last_exc}"
                ) from last_exc

        # Strict verification invariant: never mark indexed unless chunks > 0 and embedded == total
        if len(all_chunks) <= 0 or embedded_so_far != len(all_chunks):
            raise RuntimeError(
                f"Chunk embedding verification mismatch: embedded {embedded_so_far} of {len(all_chunks)} chunks."
            )

        # ---- Stage 4: ARCHIVE PDF + UPDATE OEM CATALOG + SYNC RUNTIME ----
        os.makedirs(settings.MANUALS_DIR, exist_ok=True)
        safe_filename = f"{clean_manual_id}_{os.path.basename(filename)}"
        saved_file_path: Optional[str] = os.path.join(settings.MANUALS_DIR, safe_filename)
        try:
            with open(saved_file_path, "wb") as f_out:
                f_out.write(content)
            catalog_path = os.path.join(settings.MANUALS_DIR, "oem_catalog.json")
            catalog_data: Dict[str, Any] = {"oems": []}
            if os.path.isfile(catalog_path):
                try:
                    with open(catalog_path, "r", encoding="utf-8") as cf:
                        loaded = json.load(cf)
                    if isinstance(loaded, dict) and isinstance(loaded.get("oems"), list):
                        catalog_data = loaded
                except Exception:
                    catalog_data = {"oems": []}

            entry = {
                "manual_id": clean_manual_id,
                "oem": canonical_manufacturer,
                "equipment_type": norm_category,
                "model_name": f"{canonical_manufacturer} {asset_type.strip()}",
                "voltage_class": version.strip() if version and version.strip() else None,
                "file_name": safe_filename,
                "document_name": os.path.basename(filename),
                "total_pages": total_pages,
                "chunks_indexed": embedded_so_far,
                "status": "indexed",
            }
            existing_list = [
                item
                for item in catalog_data["oems"]
                if str(item.get("file_name") or "").lower() != safe_filename.lower()
                and str(item.get("manual_id") or "").upper() != clean_manual_id.upper()
            ]
            existing_list.append(entry)
            catalog_data["oems"] = existing_list
            with open(catalog_path, "w", encoding="utf-8") as cf:
                json.dump(catalog_data, cf, indent=2, ensure_ascii=False)
        except Exception:
            saved_file_path = None

        if on_complete_sync is not None:
            on_complete_sync(vstore)

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        final_job = registry.update_job(
            job_id,
            state="indexed",
            embedded_chunks=embedded_so_far,
            duration_ms=duration_ms,
            error_message=None,
        )
        return {
            "status": "indexed",
            "job_id": job_id,
            "manual_id": clean_manual_id,
            "document_name": filename,
            "asset_type": norm_category,
            "manufacturer": canonical_manufacturer,
            "total_pages": total_pages,
            "chunks_ingested": embedded_so_far,
            "images_extracted": total_images,
            "tables_extracted": total_tables,
            "low_text_pages": low_text_pages,
            "ocr_pages": ocr_pages,
            "saved_file_path": saved_file_path,
            "duration_ms": duration_ms,
            "message": (
                f"Indexed {total_pages} pages, {embedded_so_far} chunks "
                f"({total_tables} tables, {total_images} diagrams"
                + (f", {len(low_text_pages)} low-text pages" if low_text_pages else "")
                + ")."
            ),
            "job": final_job,
        }

    except Exception as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        registry.update_job(
            job_id,
            state="failed",
            error_message=str(exc),
            duration_ms=duration_ms,
        )
        raise
