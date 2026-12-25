# GridGuard RAG Operations Guide

A quick operator guide for adding OEM PDF manuals, linking substation assets, and monitoring RAG health.

---

## 1. Adding or Updating an OEM PDF Manual

1. Open **OEM K-Base** in the left navigation sidebar (Admin or Engineer role).
2. Click **Upload PDF Manual** and fill in:
   - **Equipment PDF File:** Any OEM manual (supports large 200+ page / 20+ MB PDFs).
   - **Manual ID:** Unique identifier (e.g. `RAYCHEM_DIST_TRAFO_01`, `SIEMENS_8DA10_GIS_01`).
   - **Manufacturer:** Authoritative OEM name (note: the pipeline also inspects the PDF cover page and NEVER trusts the file name).
   - **Asset Category:** Select the asset class (automatically normalized across `Transformer` / `Power Transformer`, `Switch` / `Switchgear` / `Circuit Breaker`, etc.).
3. Click **Upload & Index**:
   - The upload runs asynchronously (`POST /api/v1/ai/assistant/manuals/ingest/async` -> `202 Accepted`).
   - Watch live progress stages: `queued -> parsing -> chunking -> embedding -> indexed` (or `failed` with exact error reason).
   - **Re-uploading the same `Manual ID`** is idempotent: all prior chunks for that `manual_id` are cleanly replaced with zero duplicates.
   - Pages with `< 15` extracted words are automatically flagged for OCR fallback and reported in the job summary.

---

## 2. Linking an Asset to an Indexed Manual

1. Open **AI Observability** (`/ai-observability`) and scroll to **RAG Index Health & Asset-to-Manual Linkage**.
2. Under **Unlinked Assets**, pick any indexed `manual_id` from the dropdown next to an asset (e.g. link `TR-CAI-001` to `RAYCHEM_DIST_TRAFO_01`, or `SW-CAI-001` to `SIEMENS_8DA10_GIS_01`).
3. Via API:
   ```bash
   PUT /assets/{asset_id}/link-manual
   {"manual_id": "RAYCHEM_DIST_TRAFO_01"}
   ```
4. **Filter Preference Cascade:** Even if an asset is unlinked or the user asks about another piece of equipment inside an asset chat, retrieval cascades cleanly across 4 scopes and reports which scope was used:
   1. `linked_manual` (exact `manual_id`)
   2. `manufacturer_and_category` (canonical manufacturer + category)
   3. `category_only` (canonical category fallback)
   4. `all_manuals` (full knowledge base fallback)

---

## 3. Reading the RAG Health Page & Chat Outcomes

Open `/ai-observability` (or `GET /api/v1/ai/assistant/rag-health`) to inspect:
- **Embedding Parity:** Confirms active query embedding model and dimension (`all-MiniLM-L6-v2`, `384d`) match the indexed ChromaDB collection.
- **Manuals Table:** Shows `status` (`indexed`, `queued/parsing/chunking/embedding`, `failed`), `pages`, `embedded_chunks / total_chunks`, `linked_assets`, and `last_error`.
- **Health Warnings:** Flags any manual with `0` embedded chunks, `failed` status, or any asset without a linked manual.

### Chat Outcome Categories
Every assistant turn returns an explicit outcome badge (never one generic refusal):
- **`ANSWERED`**: Grounded answer with verified citations (PDF page + printed page when they differ) and scope explanation.
- **`NO_MANUAL_AVAILABLE`**: No indexed manual exists for the asset's manufacturer/category; prompt to upload or link a manual.
- **`NOT_IN_MANUAL`**: Manual(s) were searched (displays chunks examined, best match score, and closest sections), and the topic is not covered.
- **`INGESTION_PENDING` / `INGESTION_FAILED`**: Target manual is still indexing (shows progress) or failed ingestion (shows exact error).

### Admin Debug Toggle
In the AI Assistant drawer header, toggle **Debug** to inspect per-turn `rewritten_query`, `filter_cascade`, `candidates_before_filter -> candidates_after_filter`, `stage_latencies_ms`, and retrieved `top_k` chunks with `dense`, `bm25`, and `rrf` scores.
