import os
import re
from typing import Any, Dict, List, Optional, Tuple
import pymupdf

from .rag.vision_ocr import extract_image_table_fallback, page_needs_vision_ocr


_KNOWN_MANUFACTURER_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\braychem\s+rpg(?:\s*\(p\)\s*ltd\.?)?\b", re.IGNORECASE), "Raychem RPG"),
    (re.compile(r"\bsiemens\s+(?:ag|energy)?\b", re.IGNORECASE), "Siemens"),
    (re.compile(r"\bschneider\s+electric\b", re.IGNORECASE), "Schneider Electric"),
    (re.compile(r"\bhitachi\s+energy\b", re.IGNORECASE), "Hitachi Energy"),
    (re.compile(r"\bge\s+(?:grid\s+solutions|vernova|power)\b", re.IGNORECASE), "GE Grid Solutions"),
    (re.compile(r"\babb\s+(?:ltd|group|power|india|inc)?\b", re.IGNORECASE), "ABB"),
    (re.compile(r"\beaton\b", re.IGNORECASE), "Eaton"),
    (re.compile(r"\bweg\b", re.IGNORECASE), "WEG"),
    (re.compile(r"\btoshiba\b", re.IGNORECASE), "Toshiba"),
]

_SECTION_HEADING_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)*)\s+([A-Z][A-Z0-9\s/&(),\-]{3,90}?):?\s*$"
)
_STANDALONE_PAGE_RE = re.compile(r"^\s*(\d{1,4})(?:\s*/\s*\d{1,4})?\s*$")
_PAGE_LABEL_RE = re.compile(r"\bpage\s+(\d{1,4})\b", re.IGNORECASE)


def extract_document_manufacturer(doc: pymupdf.Document) -> Optional[str]:
    """
    Derive equipment manufacturer strictly from document content (cover page / first 2 pages),
    NEVER from the upload filename (which may be misleading, e.g. 'ABB_...pdf' for a Raychem RPG manual).
    """
    sample_pages = min(2, len(doc))
    combined = "\n".join((doc.load_page(i).get_text("text") or "") for i in range(sample_pages))
    if not combined.strip():
        return None

    for pattern, canonical_name in _KNOWN_MANUFACTURER_PATTERNS:
        if pattern.search(combined):
            return canonical_name

    # Fallback: look for explicit "(P) Ltd." / "Pvt. Ltd." / "Inc." / "GmbH" company line on cover page
    cover_text = doc.load_page(0).get_text("text") or ""
    for line in cover_text.splitlines():
        clean = " ".join(line.split()).strip()
        if re.search(r"\b(?:Pvt\.?\s*Ltd\.?|\(P\)\s*Ltd\.?|Ltd\.?|GmbH|Inc\.?|Corp\.?)\b", clean, re.IGNORECASE):
            if 4 <= len(clean) <= 60:
                return clean

    return None


def extract_printed_page_number(raw_text: str, pdf_page_num: int) -> Optional[int]:
    """
    Extract the printed page number from page header/footer lines (e.g., printed page 29 on PDF page 30,
    or '203/214' -> 203). Guards against confusing section numbers or years with printed page numbers.
    """
    lines = [ln.strip() for ln in (raw_text or "").splitlines() if ln.strip()]
    if not lines:
        return None

    candidates = lines[:3] + lines[-3:]
    for ln in candidates:
        m = _STANDALONE_PAGE_RE.match(ln)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 2000 and abs(val - pdf_page_num) <= 30:
                return val
        m_lbl = _PAGE_LABEL_RE.search(ln)
        if m_lbl:
            val = int(m_lbl.group(1))
            if 1 <= val <= 2000 and abs(val - pdf_page_num) <= 30:
                return val
    return None


def extract_section_heading(raw_text: str) -> Optional[str]:
    """Extract primary numbered section heading(s) from page text (e.g. '6 RECOMMENDED MAINTENANCE SCHEDULE...')."""
    headings: List[str] = []
    for ln in (raw_text or "").splitlines():
        clean = " ".join(ln.split()).strip()
        if not clean or "......" in clean:
            continue
        m = _SECTION_HEADING_RE.match(clean)
        if m:
            sec_num = m.group(1)
            sec_title = m.group(2).strip().rstrip(":")
            if len(sec_title) >= 4:
                headings.append(f"{sec_num} {sec_title}")
    if not headings:
        return None
    return " | ".join(headings[:2])


def _clean_cell(val: Any) -> str:
    if val is None:
        return ""
    text = str(val).replace("<br>", " ").replace("\r", " ").replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text.replace("|", "/")


def normalize_table_rows_to_markdown(
    raw_rows: List[List[Any]],
    *,
    section_title: Optional[str] = None,
    page_num: Optional[int] = None,
    printed_page: Optional[int] = None,
) -> str:
    """
    Convert extracted PyMuPDF table rows into clean, newline-preserving Markdown while:
      - Stripping <br> and embedded newlines inside cells.
      - Forward-filling merged vertical category/frequency cells (e.g., when PyMuPDF
        leaves merged cells blank OR duplicates the serial number '2', '5', '7' into
        the Frequency column).
      - Merging multi-row subheaders (e.g., 'Minimum safe I.R. in MΩ' + '30°C | 40°C | 50°C | 60°C').
      - Prepending section title + PDF page + printed page context header.
    """
    if not raw_rows:
        return ""

    cleaned_rows: List[List[str]] = []
    for row in raw_rows:
        cells = [_clean_cell(c) for c in row]
        if any(cells):
            cleaned_rows.append(cells)

    if not cleaned_rows:
        return ""

    n_cols = max(len(r) for r in cleaned_rows)
    for r in cleaned_rows:
        while len(r) < n_cols:
            r.append("")

    header = list(cleaned_rows[0])
    body_start = 1

    # Detect two-row merged headers (e.g. Insulation Resistance table: row 0 has group header, row 1 has 30°C/40°C/50°C/60°C)
    if len(cleaned_rows) >= 3:
        row1 = cleaned_rows[1]
        empty_in_row1_edges = (not row1[0] and not row1[-1])
        has_temp_or_subhead = any(
            re.search(r"(?:°c|c|deg|kv|mv|tap|min|max)", c, re.IGNORECASE) for c in row1 if c
        )
        if empty_in_row1_edges and has_temp_or_subhead:
            # Propagate non-empty group header across blank cols in row 0, then combine with row 1
            last_group = ""
            combined_header: List[str] = []
            for c_idx in range(n_cols):
                top = header[c_idx]
                sub = row1[c_idx]
                if top:
                    last_group = top
                if top and sub:
                    combined_header.append(f"{top} ({sub})")
                elif sub:
                    combined_header.append(f"{last_group} ({sub})" if last_group else sub)
                else:
                    combined_header.append(top or f"Col{c_idx + 1}")
            header = combined_header
            body_start = 2

    body_rows = [list(r) for r in cleaned_rows[body_start:]]

    # Detect whether col 0 is a numeric serial column ('Sr. No.' / '#') and col 1 is a merged frequency/group column
    col0_is_sr = bool(re.search(r"\b(sr|s\.?no|no\.?)\b|#", header[0], re.IGNORECASE))
    col1_is_group = n_cols >= 3 and bool(
        re.search(r"\b(freq\w*|interval\w*|period\w*|category|schedule|group|stage)\b", header[1], re.IGNORECASE)
    )

    if col0_is_sr and col1_is_group:
        last_group_val = ""
        for r in body_rows:
            sr_val = r[0].strip()
            grp_val = r[1].strip()
            # PyMuPDF sometimes copies the numeric Sr. No. into merged Frequency cells (e.g. col0='2', col1='2')
            is_duplicate_sr = bool(
                grp_val
                and (
                    grp_val == sr_val
                    or (grp_val.isdigit() and sr_val.isdigit())
                )
            )
            if not grp_val or is_duplicate_sr:
                if last_group_val:
                    r[1] = last_group_val
            else:
                last_group_val = grp_val
    elif n_cols >= 2:
        # Generic merged first-column forward-fill when first column is blank on continuation rows
        last_col0 = ""
        for r in body_rows:
            if r[0].strip():
                last_col0 = r[0].strip()
            elif last_col0 and any(r[1:]):
                r[0] = last_col0

    # Replace empty headers cleanly
    header = [h if h else f"Col{i + 1}" for i, h in enumerate(header)]

    md_lines: List[str] = []
    meta_parts: List[str] = []
    if section_title:
        meta_parts.append(f"Section: {section_title}")
    if page_num is not None:
        if printed_page is not None and printed_page != page_num:
            meta_parts.append(f"PDF Page: {page_num} (Printed Page: {printed_page})")
        else:
            meta_parts.append(f"PDF Page: {page_num}")
    if meta_parts:
        md_lines.append(f"[TABLE | {' | '.join(meta_parts)}]")

    md_lines.append("| " + " | ".join(header) + " |")
    md_lines.append("| " + " | ".join(["---"] * n_cols) + " |")
    for r in body_rows:
        md_lines.append("| " + " | ".join(r) + " |")

    return "\n".join(md_lines)


def extract_page_metadata(raw_text: str, page_num: int) -> Dict[str, Any]:
    """Return structured page-level metadata (printed_page, section_title)."""
    return {
        "printed_page": extract_printed_page_number(raw_text, page_num),
        "section_title": extract_section_heading(raw_text),
    }


def extract_page_content_and_media(
    doc: pymupdf.Document,
    page_idx: int,
    manual_id: str,
    images_base_dir: str,
) -> Tuple[str, List[str], List[str]]:
    """
    Extract text, normalized structured markdown tables (with merged-cell forward-fill,
    section headings, and printed page metadata), and technical diagrams/images from a single PDF page.

    Returns:
        Tuple of:
        - combined_text: Full page text enhanced with normalized Markdown tables
        - image_urls: List of relative static URLs for diagrams/figures extracted on this page
        - tables_markdown: List of individual normalized Markdown tables found on the page
    """
    page = doc.load_page(page_idx)
    page_num = page_idx + 1

    # 1. Extract raw body text & page provenance metadata
    raw_text = page.get_text("text") or ""
    printed_page = extract_printed_page_number(raw_text, page_num)
    section_title = extract_section_heading(raw_text)

    # 2. Extract and normalize structured tables using PyMuPDF TableFinder
    #    Skip expensive TableFinder on pages without any vector drawing lines/borders.
    tables_markdown: List[str] = []
    drawings = []
    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []

    if len(drawings) >= 4:
        try:
            table_finder = page.find_tables(use_layout=False)
            if table_finder and table_finder.tables:
                for tab in table_finder.tables:
                    raw_rows = tab.extract()
                    md_tab = normalize_table_rows_to_markdown(
                        raw_rows,
                        section_title=section_title,
                        page_num=page_num,
                        printed_page=printed_page,
                    )
                    if md_tab and md_tab.strip():
                        tables_markdown.append(md_tab.strip())
        except Exception:
            # Fallback if table parsing fails on non-standard layout
            pass

    # 3. Extract technical diagrams and images
    manual_img_dir = os.path.join(images_base_dir, manual_id.strip())
    os.makedirs(manual_img_dir, exist_ok=True)
    image_urls: List[str] = []

    # A. Check for embedded raster images (photos, nameplates, meters)
    try:
        img_list = page.get_images(full=True)
        for idx, img in enumerate(img_list):
            xref = img[0]
            base_img = doc.extract_image(xref)
            if base_img:
                img_bytes = base_img.get("image")
                img_ext = base_img.get("ext", "png")
                width = base_img.get("width", 0)
                height = base_img.get("height", 0)

                # Filter out tiny icons, transparent spacers, or decorative bullets (< 50x50 px or < 1KB)
                if img_bytes and len(img_bytes) > 1024 and width >= 50 and height >= 50:
                    filename = f"page_{page_num}_img_{idx}.{img_ext}"
                    filepath = os.path.join(manual_img_dir, filename)
                    with open(filepath, "wb") as f_img:
                        f_img.write(img_bytes)
                    image_urls.append(f"/images/{manual_id.strip()}/{filename}")
    except Exception:
        pass

    # B. If no raster images were extracted, but the page has significant CAD/vector drawings
    try:
        if len(drawings) >= 15 and len(image_urls) == 0:
            diag_filename = f"page_{page_num}_diagram.png"
            diag_filepath = os.path.join(manual_img_dir, diag_filename)
            pix = page.get_pixmap(dpi=120)
            pix.save(diag_filepath)
            image_urls.append(f"/images/{manual_id.strip()}/{diag_filename}")
    except Exception:
        pass

    # C. Vision / OCR fallback when the page has raster images (e.g. scanned torque table)
    #    but PyMuPDF TableFinder extracted zero vector tables.
    if page_needs_vision_ocr(raw_text, len(tables_markdown), len(image_urls)):
        try:
            vision_enabled = os.getenv("RAG_VISION_OCR_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
            page_png = page.get_pixmap(dpi=150).tobytes("png") if vision_enabled else b""
            extracted_block, _method = extract_image_table_fallback(
                page_png,
                page_num=page_num,
                printed_page=printed_page,
                section_title=section_title,
            )
            if extracted_block:
                tables_markdown.append(extracted_block)
        except Exception:
            pass

    # 4. Integrate structured tables into text for RAG indexing
    if tables_markdown:
        tables_section = "\n\n### Technical Data Tables:\n" + "\n\n".join(tables_markdown)
        combined_text = raw_text.strip() + "\n" + tables_section
    else:
        combined_text = raw_text.strip()

    return combined_text, image_urls, tables_markdown
