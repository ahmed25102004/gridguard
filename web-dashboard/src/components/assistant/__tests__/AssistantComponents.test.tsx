import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { DashboardProvider } from "../../layout/DashboardContext";
import { AssistantDrawer } from "../AssistantDrawer";
import { ChatWindow } from "../ChatWindow";
import { CitationBadge } from "../CitationBadge";
import * as assistantApi from "../../../lib/api/assistant";
import { ApiError } from "../../../lib/api/client";

// Mock next/dynamic so react-pdf Document/Page render synchronously as verifiable test stubs
vi.mock("next/dynamic", () => ({
  default: () => {
    return function MockDynamicComponent(props: Record<string, unknown>) {
      if ("file" in props) {
        return (
          <div data-testid="mock-pdf-document" data-file={String(props.file)}>
            {props.children as React.ReactNode}
          </div>
        );
      }
      if ("pageNumber" in props) {
        return (
          <div
            data-testid="mock-pdf-page"
            data-page-number={String(props.pageNumber)}
          >
            PDF Page {String(props.pageNumber)}
          </div>
        );
      }
      return null;
    };
  },
}));

describe("Sprint 4 AI Maintenance Assistant Frontend Components", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("CitationBadge renders manual citation and jumps directly to cited page on click", async () => {
    vi.spyOn(assistantApi, "fetchManualPdfBlobUrl").mockResolvedValue(
      "blob:http://localhost/abb-manual"
    );

    const citation: assistantApi.CitationBadgeData = {
      document_name: "ABB_DIST_TRAFO_01.pdf",
      manual_id: "ABB-DIST-TRAFO-01",
      manufacturer: "ABB",
      asset_type: "Transformer",
      page_num: 17,
      similarity_score: 0.89,
      excerpt: "Buchholz relay is connected between transformer tank and conservator.",
      images: [],
    };

    render(<CitationBadge citation={citation} theme="dark" />);

    const badgeBtn = screen.getByTestId("citation-badge-17");
    expect(badgeBtn).toHaveTextContent("ABB (ABB-DIST-TRAFO-01)");
    expect(badgeBtn).toHaveTextContent("Page 17");
    expect(badgeBtn).toHaveTextContent("89%");

    // Click badge -> opens modal and jumps straight to Page 17
    fireEvent.click(badgeBtn);

    expect(screen.getByTestId("citation-pdf-modal")).toBeInTheDocument();
    expect(screen.getByTestId("pdf-current-page")).toHaveTextContent("Page 17");
    expect(
      screen.getByText(
        "Buchholz relay is connected between transformer tank and conservator."
      )
    ).toBeInTheDocument();

    await waitFor(() => {
      const pdfPage = screen.getByTestId("mock-pdf-page");
      expect(pdfPage).toHaveAttribute("data-page-number", "17");
    });
  });

  it("ChatWindow submits technician query and renders grounded response with clickable citations", async () => {
    const querySpy = vi.spyOn(assistantApi, "queryAssistant").mockResolvedValue({
      log_id: 42,
      query: "Check SF6 gas pressure on 8DA10",
      answer: "Inspect gas density monitor; lockout threshold is 0.38 MPa.",
      is_grounded: true,
      max_similarity: 0.91,
      asset_id: 1,
      latency_ms: 58.2,
      timestamp: new Date().toISOString(),
      citations: [
        {
          document_name: "861-96019-en-07-11-17.pdf",
          manual_id: "SIEMENS-8DA10-GIS-01",
          manufacturer: "Siemens",
          asset_type: "switchgear",
          page_num: 60,
          similarity_score: 0.91,
          excerpt: "Check the gas pressure in compartments pre-filled at factory.",
          images: [],
        },
      ],
    });

    render(<ChatWindow theme="dark" assetId={1} />);

    const input = screen.getByLabelText("Ask equipment manual question");
    fireEvent.change(input, {
      target: { value: "Check SF6 gas pressure on 8DA10" },
    });

    const sendBtn = screen.getByLabelText("Send query");
    fireEvent.click(sendBtn);

    await waitFor(() => {
      expect(querySpy).toHaveBeenCalledWith({
        query: "Check SF6 gas pressure on 8DA10",
        asset_id: 1,
      });
    });

    expect(
      await screen.findByText(
        "Inspect gas density monitor; lockout threshold is 0.38 MPa."
      )
    ).toBeInTheDocument();
    expect(screen.getByText("Verified Manual Answer")).toBeInTheDocument();
    expect(screen.getByTestId("citation-badge-60")).toHaveTextContent(
      "Page 60"
    );
  });

  it("ChatWindow displays friendly timeout error on 504 Gateway Timeout", async () => {
    vi.spyOn(assistantApi, "queryAssistant").mockRejectedValue(
      new ApiError(504, "AI microservice request timed out after 4.0s.")
    );

    render(<ChatWindow theme="dark" />);

    const input = screen.getByLabelText("Ask equipment manual question");
    fireEvent.change(input, {
      target: { value: "Slow upstream AI request" },
    });
    fireEvent.click(screen.getByLabelText("Send query"));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/timed out/i);
  });

  it("AssistantDrawer toggles open and closed cleanly from any page", () => {
    render(
      <DashboardProvider>
        <AssistantDrawer />
      </DashboardProvider>
    );

    const drawer = screen.getByTestId("assistant-drawer");
    expect(drawer.className).toContain("translate-x-full");

    const openBtn = screen.getByTestId("open-assistant-drawer-btn");
    fireEvent.click(openBtn);

    expect(drawer.className).toContain("translate-x-0");
    expect(screen.getByText("GridGuard AI Copilot")).toBeInTheDocument();

    const closeBtn = screen.getByLabelText("Close AI Assistant");
    fireEvent.click(closeBtn);

    expect(drawer.className).toContain("translate-x-full");
  });
});
