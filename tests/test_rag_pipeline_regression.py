"""
Automated Generic RAG Pipeline Regression Test Suite (Step 5).

Tests all 10 required generic scenarios across multiple manufacturers and asset types
(Transformer + Switchgear) without hardcoding answers, plus Telemetry Physics Sanity
Checking and Before/After verification on Query A, B, and C.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
AI_SERVICE_DIR = ROOT_DIR / "ai-service"
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from src.embeddings.embedder import MockEmbedder  # noqa: E402
from src.main import _sync_rag_runtime, app, get_ingestion_registry  # noqa: E402
from src.rag.llm_router import get_llm_router  # noqa: E402
from src.rag.metadata_normalizer import (  # noqa: E402
    normalize_asset_category,
    normalize_manufacturer,
)
from src.rag.telemetry_sanity import check_telemetry_sanity  # noqa: E402
from src.vector_store import VectorStoreManager  # noqa: E402


def _build_pdf_bytes(pages: list[str]) -> bytes:
    """Create a valid multi-page PDF document in memory using PyMuPDF."""
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page(width=595, height=842)
        rect = pymupdf.Rect(36, 36, 559, 806)
        page.insert_textbox(rect, text, fontsize=10, fontname="helv")
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


@pytest.fixture(scope="function")
def isolated_ai_client(tmp_path: Path, monkeypatch):
    """
    Runs the FastAPI ai-service app against an isolated temporary ChromaDB,
    SQLite ingestion registry, and deterministic MockEmbedder (offline, fast, 384-dim).
    """
    chroma_dir = str(tmp_path / "chroma")
    manuals_dir = str(tmp_path / "manuals")
    images_dir = str(tmp_path / "images")
    os.makedirs(chroma_dir, exist_ok=True)
    os.makedirs(manuals_dir, exist_ok=True)
    os.makedirs(images_dir, exist_ok=True)

    monkeypatch.setattr("src.config.settings.CHROMA_PERSIST_DIR", chroma_dir)
    monkeypatch.setattr("src.config.settings.MANUALS_DIR", manuals_dir)
    monkeypatch.setattr("src.config.settings.IMAGES_DIR", images_dir)
    monkeypatch.setattr("src.config.settings.GEMINI_API_KEY", "")

    vstore = VectorStoreManager(
        persist_directory=chroma_dir,
        collection_name="test_regression_manuals",
        embedder=MockEmbedder(dimension=384),
    )
    monkeypatch.setattr("src.main.get_vector_store", lambda: vstore)
    monkeypatch.setattr("src.vector_store.get_vector_store", lambda: vstore)
    get_llm_router().invalidate_cache()
    _sync_rag_runtime(vstore, force=True)

    with TestClient(app) as tc:
        yield tc, vstore


def _sample_transformer_pdf() -> bytes:
    return _build_pdf_bytes(
        [
            "Raychem RPG (P) Ltd.\nOperation & Maintenance Manual\nDistribution Transformer 11kV - 33kV\nPage 1",
            (
                "3.09 BUCHHOLZ RELAY\n"
                "The Buchholz (gas / liquid operated) relay is fitted in the pipe between tank and conservator.\n"
                "An alarm indicates slow gas accumulation due to minor internal arcing, insulation degradation, or low oil level.\n"
                "A trip indicates severe internal fault or sudden oil surge; isolate transformer immediately and test gas combustibility.\n"
                "Page 2"
            ),
            (
                "6 RECOMMENDED MAINTENANCE SCHEDULE FOR TRANSFORMER\n"
                "| Sr. No. | Frequency | Equipment | Inspection | Corrective Action |\n"
                "| --- | --- | --- | --- | --- |\n"
                "| 1 | Hourly/Daily | Ambient Temp | Record temperature | - |\n"
                "| 2 | Hourly/Daily | Oil Level | Check gauge | Top up oil if low |\n"
                "| 3 | Weekly | Silica Gel Breather | Check color | Replace if pink |\n"
                "| 4 | Quarterly | Bushings | Inspect cracks and dirt | Clean or replace |\n"
                "| 5 | Yearly | Insulating Oil | Test BDV (>50 kV) | Filter or dehydrate oil |\n"
                "Page 3"
            ),
        ]
    )


def _sample_switchgear_pdf() -> bytes:
    return _build_pdf_bytes(
        [
            "Siemens AG\nInstallation and Operating Instructions\n8DA10 Fixed-Mounted Vacuum Circuit-Breaker Switchgear up to 40.5 kV\nPage 1",
            (
                "4.3 TIGHTENING TORQUES FOR 8DA10 SWITCHGEAR\n"
                "All busbar and flange connections on 8DA10 switchgear must be tightened using a calibrated torque wrench.\n"
                "M8 bolts: 20 Nm. M10 bolts: 40 Nm. M12 busbar bolts: 70 Nm. M16 foundation bolts: 140 Nm.\n"
                "SF6 gas minimum functional pressure is 0.38 MPa (lockout threshold).\n"
                "Page 2"
            ),
        ]
    )


# -----------------------------------------------------------------------------
# Test 1: Upload reaches "indexed" with chunks > 0; failure path shows explicit reason
# -----------------------------------------------------------------------------
def test_01_upload_observable_indexed_and_failure_reason(isolated_ai_client):
    client, _vstore = isolated_ai_client
    pdf = _sample_transformer_pdf()

    resp = client.post(
        "/ingest/manual",
        data={
            "manual_id": "RAYCHEM_TRAFO_01",
            "manufacturer": "Raychem RPG",
            "asset_type": "Transformer",
            "version": "Rev 2",
        },
        files={"file": ("raychem_om.pdf", pdf, "application/pdf")},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["chunks_ingested"] > 0
    assert body["job_id"] is not None

    job = client.get(f"/ingest/jobs/{body['job_id']}").json()
    assert job["state"] == "indexed"
    assert job["total_chunks"] == job["embedded_chunks"] > 0

    # Failure path: corrupted PDF must record explicit failure state & error message
    bad_resp = client.post(
        "/ingest/manual",
        data={
            "manual_id": "BROKEN_PDF_01",
            "manufacturer": "Siemens",
            "asset_type": "Switchgear",
        },
        files={"file": ("corrupt.pdf", b"NOT_A_REAL_PDF_STREAM", "application/pdf")},
    )
    assert bad_resp.status_code == 400
    health = client.get("/rag/health").json()
    failed = [m for m in health["manuals"] if m["manual_id"] == "BROKEN_PDF_01"]
    assert len(failed) == 1
    assert failed[0]["status"] == "failed"
    assert failed[0]["last_error"]


# -----------------------------------------------------------------------------
# Test 2: Asset linked to manual -> factual question -> ANSWERED with page citation
# -----------------------------------------------------------------------------
def test_02_linked_manual_factual_query_answered_with_citation(isolated_ai_client):
    client, _ = isolated_ai_client
    client.post(
        "/ingest/manual",
        data={"manual_id": "RAYCHEM_TRAFO_01", "manufacturer": "Raychem RPG", "asset_type": "Transformer"},
        files={"file": ("raychem_om.pdf", _sample_transformer_pdf(), "application/pdf")},
    )

    q = client.post(
        "/query",
        json={
            "query": "What does the Buchholz relay alarm indicate according to the manual?",
            "manual_id": "RAYCHEM_TRAFO_01",
            "manufacturer": "Raychem RPG",
            "asset_type": "Transformer",
        },
    )
    assert q.status_code == 200
    data = q.json()
    assert data["outcome_category"] == "ANSWERED"
    assert data["is_grounded"] is True
    assert data["scope_used"] == "linked_manual"
    assert any(c["page_num"] == 2 and c["manual_id"] == "RAYCHEM_TRAFO_01" for c in data["citations"])
    assert data["debug_trace"]["candidates_after_filter"] > 0


# -----------------------------------------------------------------------------
# Test 3: Asset with NO manual -> NO_MANUAL_AVAILABLE (not generic refusal)
# -----------------------------------------------------------------------------
def test_03_no_manual_returns_explicit_no_manual_available(isolated_ai_client):
    client, _ = isolated_ai_client
    q = client.post(
        "/query",
        json={
            "query": "What is the cable insulation rating?",
            "manufacturer": "El Sewedy Electric",
            "asset_type": "Cable",
        },
    )
    assert q.status_code == 200
    data = q.json()
    assert data["outcome_category"] == "NO_MANUAL_AVAILABLE"
    assert "No manual is indexed" in data["answer"]
    assert "El Sewedy Electric" in data["answer"]


# -----------------------------------------------------------------------------
# Test 4: Question outside manual scope -> NOT_IN_MANUAL with zero invented facts
# -----------------------------------------------------------------------------
def test_04_out_of_scope_question_returns_not_in_manual(isolated_ai_client):
    client, _ = isolated_ai_client
    client.post(
        "/ingest/manual",
        data={"manual_id": "RAYCHEM_TRAFO_01", "manufacturer": "Raychem RPG", "asset_type": "Transformer"},
        files={"file": ("raychem_om.pdf", _sample_transformer_pdf(), "application/pdf")},
    )

    q = client.post(
        "/query",
        json={
            "query": "What is the nuclear turbine steam pressure setpoint in bar?",
            "manual_id": "RAYCHEM_TRAFO_01",
            "manufacturer": "Raychem RPG",
            "asset_type": "Transformer",
        },
    )
    assert q.status_code == 200
    data = q.json()
    assert data["outcome_category"] == "NOT_IN_MANUAL"
    assert data["is_grounded"] is False
    assert "chunks examined" in data["answer"]
    assert "best match score" in data["answer"]


# -----------------------------------------------------------------------------
# Test 5: Odd metadata casing & synonyms still match
# -----------------------------------------------------------------------------
def test_05_metadata_casing_and_synonyms_match(isolated_ai_client):
    assert normalize_asset_category("TRANSFORMER") == "transformer"
    assert normalize_asset_category("Power Transformer") == "transformer"
    assert normalize_asset_category("Switch") == "switchgear"
    assert normalize_asset_category("Switch / Circuit Breaker") == "switchgear"
    assert normalize_manufacturer("Raychem RPG (P) Ltd.") == "Raychem RPG"
    assert normalize_manufacturer("siemens ag") == "Siemens"

    client, _ = isolated_ai_client
    client.post(
        "/ingest/manual",
        data={
            "manual_id": "SIEMENS_SWG_01",
            "manufacturer": "Siemens AG",
            "asset_type": "Switch / Circuit Breaker",
        },
        files={"file": ("8da10.pdf", _sample_switchgear_pdf(), "application/pdf")},
    )

    # Query using DB Asset enum casing ("Switch" + "SIEMENS")
    q = client.post(
        "/query",
        json={
            "query": "What are the tightening torques for 8DA10 switchgear bolts?",
            "manufacturer": "SIEMENS",
            "asset_type": "Switch",
        },
    )
    assert q.status_code == 200
    data = q.json()
    assert data["outcome_category"] == "ANSWERED"
    assert data["scope_used"] == "manufacturer_and_category"
    assert any(c["manual_id"] == "SIEMENS_SWG_01" for c in data["citations"])


# -----------------------------------------------------------------------------
# Test 6: Table query returns ALL rows without omission or truncation
# -----------------------------------------------------------------------------
def test_06_table_query_returns_all_rows_without_omission(isolated_ai_client):
    client, _ = isolated_ai_client
    client.post(
        "/ingest/manual",
        data={"manual_id": "RAYCHEM_TRAFO_01", "manufacturer": "Raychem RPG", "asset_type": "Transformer"},
        files={"file": ("raychem_om.pdf", _sample_transformer_pdf(), "application/pdf")},
    )

    q = client.post(
        "/query",
        json={
            "query": "According to Section 6 (Recommended Maintenance Schedule), list all inspection frequencies (Hourly/Daily, Weekly, Quarterly, Yearly).",
            "manual_id": "RAYCHEM_TRAFO_01",
        },
    )
    assert q.status_code == 200
    data = q.json()
    assert data["outcome_category"] == "ANSWERED"
    combined_ctx = " ".join(c["excerpt"] for c in data["citations"]) + " " + data["answer"]
    for required_row in ("Ambient Temp", "Oil Level", "Silica Gel Breather", "Bushings", "Insulating Oil"):
        assert required_row in combined_ctx


# -----------------------------------------------------------------------------
# Test 7: Keyword-only query is rewritten and still retrieves
# -----------------------------------------------------------------------------
def test_07_keyword_only_query_rewritten_and_retrieves(isolated_ai_client):
    client, _ = isolated_ai_client
    client.post(
        "/ingest/manual",
        data={"manual_id": "RAYCHEM_TRAFO_01", "manufacturer": "Raychem RPG", "asset_type": "Transformer"},
        files={"file": ("raychem_om.pdf", _sample_transformer_pdf(), "application/pdf")},
    )

    q = client.post(
        "/query",
        json={
            "query": "buchholz fault alarm protection",
            "manufacturer": "Raychem RPG",
            "asset_type": "Transformer",
        },
    )
    assert q.status_code == 200
    data = q.json()
    assert data["outcome_category"] == "ANSWERED"
    assert data["debug_trace"]["rewritten_query"] != "buchholz fault alarm protection"


# -----------------------------------------------------------------------------
# Test 8: Multi-manual store + misleading filename ("ABB") NEVER leaks manufacturer
# -----------------------------------------------------------------------------
def test_08_multi_manual_no_filename_leak_and_fallback_routing(isolated_ai_client):
    client, _ = isolated_ai_client

    # Upload Raychem RPG transformer manual with MISLEADING filename & form value "ABB"
    ing1 = client.post(
        "/ingest/manual",
        data={"manual_id": "TRAFO_MISLEADING_01", "manufacturer": "ABB", "asset_type": "Transformer"},
        files={"file": ("ABB_DIST_TRAFO_01_manual.pdf", _sample_transformer_pdf(), "application/pdf")},
    )
    assert ing1.status_code == 201
    # Cover page content ("Raychem RPG (P) Ltd.") MUST override misleading "ABB" filename/form!
    assert ing1.json()["manufacturer"] == "Raychem RPG"

    # Upload Siemens 8DA10 Switchgear manual
    ing2 = client.post(
        "/ingest/manual",
        data={"manual_id": "SIEMENS_8DA10_01", "manufacturer": "Siemens", "asset_type": "Switch / Circuit Breaker"},
        files={"file": ("861-96019-en-07-11-17.pdf", _sample_switchgear_pdf(), "application/pdf")},
    )
    assert ing2.status_code == 201
    assert ing2.json()["manufacturer"] == "Siemens"

    # Query B on asset TR-CAI-001 (Raychem RPG / Transformer)
    qb = client.post(
        "/query",
        json={
            "query": "What does the Buchholz relay alarm indicate according to the manual?",
            "manufacturer": "Raychem RPG",
            "asset_type": "Transformer",
        },
    ).json()
    assert qb["outcome_category"] == "ANSWERED"
    assert all(c["manufacturer"] == "Raychem RPG" for c in qb["citations"])
    assert "ABB" not in qb["answer"]

    # Query C (8DA10 switchgear torques) asked from TR-CAI-001 chat -> cascades to all_manuals fallback!
    qc = client.post(
        "/query",
        json={
            "query": "tightening torques for the 8DA10 switchgear",
            "manufacturer": "Raychem RPG",
            "asset_type": "Transformer",
        },
    ).json()
    assert qc["outcome_category"] == "ANSWERED"
    assert qc["scope_used"] == "all_manuals"
    assert any(c["manual_id"] == "SIEMENS_8DA10_01" and c["manufacturer"] == "Siemens" for c in qc["citations"])


# -----------------------------------------------------------------------------
# Test 9: Large file (200+ pages) ingests via async job without timeout
# -----------------------------------------------------------------------------
def test_09_large_210_page_pdf_async_ingestion_no_timeout(isolated_ai_client):
    client, _ = isolated_ai_client
    pages = [
        f"Siemens Energy\n8DA10 High Voltage Switchgear Manual\nSection {i}.1 Technical Procedure\n"
        f"Inspect compartment {i}, verify SF6 gas pressure >= 0.38 MPa, and check interlocks.\nPage {i}"
        for i in range(1, 211)
    ]
    large_pdf = _build_pdf_bytes(pages)

    resp = client.post(
        "/ingest/manual/async",
        data={
            "manual_id": "LARGE_SIEMENS_210P",
            "manufacturer": "Siemens",
            "asset_type": "Switchgear",
            "version": "Rev 11",
        },
        files={"file": ("siemens_210p.pdf", large_pdf, "application/pdf")},
    )
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]

    # Poll until indexed (TestClient runs BackgroundTasks synchronously before returning)
    status_resp = client.get(f"/ingest/jobs/{job_id}").json()
    assert status_resp["state"] == "indexed"
    assert status_resp["total_pages"] == 210
    assert status_resp["total_chunks"] >= 210
    assert status_resp["embedded_chunks"] == status_resp["total_chunks"]


# -----------------------------------------------------------------------------
# Test 10: Re-upload same manual_id -> cleanly replaces chunks (zero duplicates)
# -----------------------------------------------------------------------------
def test_10_reupload_same_manual_id_replaces_without_duplicates(isolated_ai_client):
    client, vstore = isolated_ai_client
    pdf = _sample_transformer_pdf()

    r1 = client.post(
        "/ingest/manual",
        data={"manual_id": "IDEMPOTENT_TRAFO_01", "manufacturer": "Raychem RPG", "asset_type": "Transformer"},
        files={"file": ("raychem_v1.pdf", pdf, "application/pdf")},
    )
    assert r1.status_code == 201
    count_after_first = vstore.count()

    r2 = client.post(
        "/ingest/manual",
        data={"manual_id": "IDEMPOTENT_TRAFO_01", "manufacturer": "Raychem RPG", "asset_type": "Transformer"},
        files={"file": ("raychem_v2.pdf", pdf, "application/pdf")},
    )
    assert r2.status_code == 201
    assert vstore.count() == count_after_first


# -----------------------------------------------------------------------------
# Bonus Test 11: Live Telemetry Physical Sanity Checker
# -----------------------------------------------------------------------------
def test_11_telemetry_physics_sanity_check_flags_inconsistent_current():
    warnings = check_telemetry_sanity(
        asset_code="TR-CAI-001",
        asset_type="Transformer",
        capacity_kva=25000.0,
        voltage_rating_kv=33.0,
        telemetry={
            "voltage_rms": 230.2,
            "current_a": 12.4,
            "load_percent": 92.0,
            "temperature_c": 88.5,
        },
    )
    assert any("12.4 A" in w and "25 MVA" in w for w in warnings)
    assert any("LV/PT-secondary" in w for w in warnings)

    # Consistent reading produces 0 warnings
    clean = check_telemetry_sanity(
        asset_code="TR-CAI-001",
        asset_type="Transformer",
        capacity_kva=25000.0,
        voltage_rating_kv=33.0,
        telemetry={"current_a": 402.0, "load_percent": 92.0, "temperature_c": 78.0},
    )
    assert clean == []


# -----------------------------------------------------------------------------
# Bonus Test 12: Delete Manual cleanly removes vectors, registry, catalog & subfolder PDFs
# -----------------------------------------------------------------------------
def test_12_delete_manual_removes_vectors_registry_and_archived_pdfs(isolated_ai_client):
    import json
    from src.config import settings

    client, vstore = isolated_ai_client
    pdf = _sample_transformer_pdf()

    # 1. Ingest a manual -> creates vectors, registry record, archived PDF, and catalog entry
    r = client.post(
        "/ingest/manual",
        data={"manual_id": "DEL-TRAFO-01", "manufacturer": "Raychem RPG", "asset_type": "Transformer"},
        files={"file": ("raychem_del.pdf", pdf, "application/pdf")},
    )
    assert r.status_code == 201
    assert vstore.count() > 0

    # Also place a subfolder copy with underscore naming to verify recursive subfolder cleanup
    sub_dir = Path(settings.MANUALS_DIR) / "Raychem"
    sub_dir.mkdir(parents=True, exist_ok=True)
    sub_pdf = sub_dir / "DEL_TRAFO_01_legacy.pdf"
    sub_pdf.write_bytes(pdf)
    root_pdf = Path(settings.MANUALS_DIR) / "DEL-TRAFO-01_raychem_del.pdf"
    assert root_pdf.is_file()

    # 2. Delete the manual
    del_resp = client.delete("/manual/DEL-TRAFO-01")
    assert del_resp.status_code == 200
    body = del_resp.json()
    assert body["status"] == "success"
    assert body["manual_id"] == "DEL-TRAFO-01"
    assert "DEL-TRAFO-01_raychem_del.pdf" in body["deleted_files"]
    assert "DEL_TRAFO_01_legacy.pdf" in body["deleted_files"]

    # 3. Verify ChromaDB chunks, SQLite registry, archived PDFs (root + subfolder), and catalog are clean
    assert vstore.count() == 0
    assert not root_pdf.exists()
    assert not sub_pdf.exists()

    health = client.get("/rag/health").json()
    assert all(m["manual_id"] != "DEL-TRAFO-01" for m in health["manuals"])

    catalog_path = Path(settings.MANUALS_DIR) / "oem_catalog.json"
    if catalog_path.is_file():
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        assert all(
            str(item.get("manual_id") or "").upper() != "DEL-TRAFO-01"
            for item in catalog.get("oems", [])
        )
