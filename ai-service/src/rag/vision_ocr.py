"""
GridGuard Vision / OCR Extractor for Image-Based Technical Tables in OEM PDFs.

Solves the scanned/rasterized table gap (e.g., Section 3.17 bolt torque tables
embedded as raster images inside transformer OEM manuals):
  1. Detects candidate pages containing raster images without text-extractable tables.
  2. Uses Gemini Vision API (when `RAG_VISION_OCR_ENABLED=true` and `GEMINI_API_KEY` is set)
     to transcribe technical tables verbatim into Markdown.
  3. Falls back to local `pytesseract` OCR if installed.
  4. If neither Vision nor local OCR is available, emits an explicit machine-readable
     notice (`[IMAGE_TABLE_UNEXTRACTED]`) so the RAG assistant transparently alerts
     engineers instead of giving a false "Not specified" answer.
"""
from __future__ import annotations

import base64
import io
import logging
import os
import re
from typing import Optional

import httpx

logger = logging.getLogger("gridguard.vision_ocr")

_TABLE_HINT_RE = re.compile(
    r"\b(table|torque|tightening|schedule|rating|specification|chart|bolting|clearance|insulation)\b",
    re.IGNORECASE,
)


def page_needs_vision_ocr(
    raw_text: str,
    tables_count: int,
    raster_images_count: int,
) -> bool:
    """
    Heuristic to identify PDF pages that likely contain an image-based table
    PyMuPDF's vector TableFinder could not parse.
    """
    if tables_count > 0 or raster_images_count == 0:
        return False
    stripped = (raw_text or "").strip()
    if len(stripped) < 180:
        return True
    if _TABLE_HINT_RE.search(stripped) and "|" not in stripped:
        return True
    return False


def extract_table_via_gemini_vision(
    image_bytes: bytes,
    *,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    timeout_seconds: float = 20.0,
) -> Optional[str]:
    """Transcribes a rasterized technical table image into exact Markdown via Gemini Vision."""
    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        return None
    vision_model = (model or os.getenv("GEMINI_VISION_MODEL", "gemini-2.0-flash")).strip()
    b64_img = base64.b64encode(image_bytes).decode("ascii")

    prompt = (
        "You are a precision electrical engineering OCR engine. "
        "Transcribe ALL tables and numerical technical data visible in this substation OEM manual page "
        "into clean GitHub-Flavored Markdown tables. Preserve exact headers, units (Nm, kV, MΩ, °C, bar), "
        "and row values verbatim. Do NOT summarize, omit rows, or invent missing values. "
        "If there is no table or readable technical text in the image, reply with exactly: NO_TABLE"
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{vision_model}:generateContent"
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/png", "data": b64_img}},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 2048},
    }

    try:
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(url, params={"key": key}, json=payload)
        if resp.status_code != 200:
            logger.warning("Gemini Vision OCR returned HTTP %s", resp.status_code)
            return None
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        if not text or text.upper() == "NO_TABLE":
            return None
        return text
    except Exception as exc:
        logger.warning("Gemini Vision OCR request failed: %s", exc)
        return None


def extract_text_via_local_tesseract(image_bytes: bytes) -> Optional[str]:
    """Optional offline OCR fallback via pytesseract + Pillow when installed."""
    try:
        import pytesseract
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            text = pytesseract.image_to_string(img)
        cleaned = (text or "").strip()
        return cleaned if len(cleaned) >= 20 else None
    except Exception:
        return None


def extract_image_table_fallback(
    page_png_bytes: bytes,
    *,
    page_num: int,
    printed_page: Optional[int] = None,
    section_title: Optional[str] = None,
    enable_vision: Optional[bool] = None,
) -> tuple[str, str]:
    """
    Runs Vision/OCR extraction on a rendered page PNG when PyMuPDF finds raster
    images but zero vector tables.

    Returns `(extracted_markdown_or_notice, method_used)` where `method_used` is
    one of: `"gemini_vision"`, `"tesseract_ocr"`, or `"unextracted_notice"`.
    """
    vision_flag = (
        enable_vision
        if enable_vision is not None
        else os.getenv("RAG_VISION_OCR_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
    )

    page_meta = (
        f"PDF Page: {page_num} (Printed Page: {printed_page})"
        if printed_page is not None and printed_page != page_num
        else f"PDF Page: {page_num}"
    )
    sec_meta = f"Section: {section_title} | " if section_title else ""

    if vision_flag:
        vision_timeout = float(os.getenv("RAG_VISION_OCR_TIMEOUT", "10.0"))
        vision_md = extract_table_via_gemini_vision(page_png_bytes, timeout_seconds=vision_timeout)
        if vision_md:
            header = f"[VISION_OCR_TABLE | {sec_meta}{page_meta}]\n"
            return header + vision_md, "gemini_vision"

    ocr_text = extract_text_via_local_tesseract(page_png_bytes)
    if ocr_text:
        header = f"[LOCAL_OCR_TEXT | {sec_meta}{page_meta}]\n"
        return header + ocr_text, "tesseract_ocr"

    notice = (
        f"[IMAGE_TABLE_UNEXTRACTED | {sec_meta}{page_meta}] "
        "This page contains an embedded image/scanned table that could not be parsed as text. "
        "Inspect the official OEM PDF page image directly before executing maintenance."
    )
    return notice, "unextracted_notice"
