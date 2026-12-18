"""
GridGuard AI - Table-Based Maintenance Schedule & Technical Table RAG Regression Tests

Verifies end-to-end fixes for Causes A-E:
  A. Atomic table-aware parsing & chunking (no mid-row slicing, merged-cell forward-fill).
  B. Neighbor-chunk expansion + higher top-k for table/schedule queries.
  C. Multi-frequency query decomposition (7 frequency groups).
  D. Generation prompt completeness rules + raised max_tokens + anti-false-negative wording.
  E. Metadata hygiene (cover-page manufacturer 'Raychem RPG' overrides misleading 'ABB_' filename)
     and dual PDF/printed page citations (PDF page 30, printed page 29).
"""

from __future__ import annotations

import glob
from pathlib import Path
from typing import List

import pymupdf
import pytest

from src.embeddings.embedder import chunk_text_by_page
from src.extraction import (
    extract_document_manufacturer,
    extract_page_content_and_media,
    extract_page_metadata,
    normalize_table_rows_to_markdown,
)
from src.prompts.qa_prompt import build_qa_prompt, format_context_block
from src.rag.query_understanding import understand_query
from src.schemas.document import Citation


def _find_raychem_manual() -> Path:
    matches = glob.glob("ai-service/data/manuals/ABB/*.pdf")
    if not matches:
        matches = glob.glob("data/manuals/ABB/*.pdf")
    if not matches:
        pytest.skip("Raychem RPG / ABB transformer manual PDF not present locally.")
    return Path(matches[0])


def test_cover_page_manufacturer_overrides_misleading_filename():
    """Cover page states Raychem RPG (P) Ltd., never ABB despite filename prefix."""
    pdf_path = _find_raychem_manual()
    doc = pymupdf.open(str(pdf_path))
    try:
        mfr = extract_document_manufacturer(doc)
        assert mfr == "Raychem RPG"
    finally:
        doc.close()


def test_page_30_table_normalized_with_all_23_rows_and_forward_filled_frequencies():
    """Page 30 maintenance schedule must be ONE atomic Markdown table chunk with all 23 rows & 7 frequencies."""
    pdf_path = _find_raychem_manual()
    doc = pymupdf.open(str(pdf_path))
    try:
        p30_text, p30_imgs, p30_tables = extract_page_content_and_media(
            doc, 29, "TEST_TABLE", "ai-service/data/images"
        )
        pmeta = extract_page_metadata(p30_text, 30)
        assert pmeta["printed_page"] == 29
        assert pmeta["section_title"] and "6 RECOMMENDED MAINTENANCE SCHEDULE" in pmeta["section_title"]
        assert len(p30_tables) == 1

        table_md = p30_tables[0]
        assert "<br>" not in table_md
        assert "PDF Page: 30 (Printed Page: 29)" in table_md

        # Verify all 23 numbered rows and all 7 frequency groups are present and forward-filled
        data_rows = [
            ln for ln in table_md.splitlines()
            if ln.startswith("| ") and not ln.startswith("| Sr.") and not ln.startswith("| ---")
        ]
        assert len(data_rows) == 23

        freq_counts = {
            "Hourly / Daily": 0,
            "Weekly": 0,
            "Quarterly": 0,
            "Half Yearly": 0,
            "Yearly": 0,
            "Two Years": 0,
            "3-5 Years": 0,
        }
        for row in data_rows:
            cols = [c.strip() for c in row.strip("|").split("|")]
            assert len(cols) == 5
            freq = cols[1]
            assert freq in freq_counts, f"Unexpected frequency cell value: {freq!r} in row {row!r}"
            freq_counts[freq] += 1

        assert freq_counts == {
            "Hourly / Daily": 3,
            "Weekly": 5,
            "Quarterly": 3,
            "Half Yearly": 2,
            "Yearly": 4,
            "Two Years": 3,
            "3-5 Years": 3,
        }

        # Chunking must keep the entire 23-row table as ONE atomic chunk with newlines intact
        chunks = chunk_text_by_page(
            text=p30_text,
            page_num=30,
            manual_id="ABB_DIST_TRAFO_01",
            asset_type="transformer",
            manufacturer="ABB",
            document_name=pdf_path.name,
            images=p30_imgs,
            tables=p30_tables,
            printed_page=pmeta["printed_page"],
            section_title=pmeta["section_title"],
            content_manufacturer="Raychem RPG",
        )
        table_chunks = [c for c in chunks if c.metadata.get("has_table")]
        assert len(table_chunks) == 1
        assert "\n| 23 | 3-5 Years | Core & Windings |" in table_chunks[0].chunk_text
        assert table_chunks[0].metadata["printed_page"] == 29
        assert table_chunks[0].metadata["content_manufacturer"] == "Raychem RPG"
    finally:
        doc.close()


def test_section_4_02_05_insulation_resistance_table_atomic_and_headers_merged():
    """Section 4.02.05 IR table (PDF page 25, printed page 24) keeps merged temp headers & all 3 voltage rows."""
    pdf_path = _find_raychem_manual()
    doc = pymupdf.open(str(pdf_path))
    try:
        p25_text, _, p25_tables = extract_page_content_and_media(
            doc, 24, "TEST_TABLE", "ai-service/data/images"
        )
        pmeta = extract_page_metadata(p25_text, 25)
        assert pmeta["printed_page"] == 24
        assert any("4.02.05" in (pmeta["section_title"] or "") for _ in [1])
        assert len(p25_tables) >= 1

        ir_table = p25_tables[0]
        assert "22 or 33" in ir_table and "500" in ir_table and "2500" in ir_table
        assert "11 or 6.6" in ir_table and "200" in ir_table and "1000" in ir_table
        assert "0.433" in ir_table and "100" in ir_table and "60" in ir_table
    finally:
        doc.close()


def test_query_decomposition_splits_7_maintenance_frequencies():
    """Multi-frequency Section 6 prompt decomposes into 7 targeted sub-queries."""
    q = (
        "According to Section 6 (Recommended Maintenance Schedule for Transformer), provide a "
        "structured maintenance schedule grouped by inspection frequency (Hourly/Daily, Weekly, "
        "Quarterly, Half-Yearly, Yearly, Every Two Years, Every 3-5 Years)."
    )
    qu = understand_query(q)
    assert qu.requests_table is True
    assert qu.requested_section == "6"
    assert len(qu.requested_categories) == 7
    assert len(qu.decomposed_subqueries) == 7
    assert any("Quarterly" in sq for sq in qu.decomposed_subqueries)
    assert any("Half Yearly" in sq for sq in qu.decomposed_subqueries)
    assert any("3-5 Years" in sq for sq in qu.decomposed_subqueries)


def test_prompt_metadata_hygiene_and_strict_not_specified_rules():
    """Context block reports cover manufacturer (Raychem RPG), dual pages, and anti-false-negative rules."""
    cit = Citation(
        document_name="ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
        manual_id="ABB_DIST_TRAFO_01",
        manufacturer="ABB",
        content_manufacturer="Raychem RPG",
        asset_type="transformer",
        page_num=30,
        printed_page=29,
        section_title="6 RECOMMENDED MAINTENANCE SCHEDULE FOR TRANSFORMER",
        has_table=True,
        similarity_score=0.88,
        excerpt="| 1 | Hourly / Daily | Ambient Temp. | For reference | - |",
    )
    ctx = format_context_block([cit])
    assert "Document Manufacturer (from cover content): Raychem RPG" in ctx
    assert "Manufacturer: ABB" not in ctx
    assert "PDF Page: 30 (Printed Page: 29)" in ctx

    prompt = build_qa_prompt(
        query="Provide Section 6 schedule grouped by Weekly, Quarterly, Half-Yearly.",
        citations=[cit],
    )
    assert "Retrieval incomplete for this category" in prompt
    assert "NEVER treat a file name" in prompt
    assert "COMPLETENESS SELF-CHECK" in prompt
