"""
GridGuard AI - Automated Inspection Report Summarizer API Router (Sprint 7, Student 4)

Exposes:
  POST /agents/summarize-asset  (and /api/v1/agents/summarize-asset)
    Generates an executive 3-paragraph substation asset inspection brief grounded
    strictly in 30-day asset logs and verbatim OEM manual references.
    Supports `format=json` (default, includes structured Markdown), `format=markdown`,
    or `format=pdf` (on-demand executive A4 PDF).
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Header, Query, Response

from ..agents.report_summarizer import (
    get_report_summarizer,
    render_inspection_brief_pdf,
)
from ..schemas.summary import (
    AssetInspectionSummaryResponse,
    SummarizeAssetRequest,
)

router = APIRouter(
    prefix="/agents",
    tags=["AI Agents — Automated Inspection Report Summarizer"],
)
summary_router = router


@router.post(
    "/summarize-asset",
    response_model=AssetInspectionSummaryResponse,
    summary="Synthesize 30-Day Executive Asset Inspection Brief (JSON / Markdown / PDF)",
)
def summarize_asset_inspection(
    request: SummarizeAssetRequest,
    format: Optional[Literal["json", "markdown", "pdf"]] = Query(
        default=None,
        description="Optional response format override: 'json', 'markdown', or 'pdf'.",
    ),
    authorization: Optional[str] = Header(default=None),
):
    effective_format = format or request.output_format
    agent = get_report_summarizer()
    summary = agent.summarize_asset(request, auth_header=authorization)

    safe_asset = "".join(c if c.isalnum() or c in "-_" else "_" for c in summary.asset_id)
    if effective_format == "markdown":
        return Response(
            content=summary.markdown_report.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="inspection_brief_{safe_asset}.md"',
                "X-Generation-Ms": str(summary.generation_ms),
            },
        )
    if effective_format == "pdf":
        pdf_bytes = render_inspection_brief_pdf(summary)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="inspection_brief_{safe_asset}.pdf"',
                "X-Generation-Ms": str(summary.generation_ms),
            },
        )
    return summary
