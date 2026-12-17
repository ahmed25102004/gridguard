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
    localStorage.clear();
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
    expect(screen.getByText("GridGuard AI Assistant")).toBeInTheDocument();

    const closeBtn = screen.getByLabelText("Close AI Assistant");
    fireEvent.click(closeBtn);

    expect(drawer.className).toContain("translate-x-full");
  });

  it("ChatWindow supports multiple saved chats, switching history, renaming, deleting, and starting a New Chat", async () => {
    localStorage.setItem("access_token", "fake-jwt-token");
    localStorage.setItem("gridguard_active_chat_session_id", "11");

    const nowIso = new Date().toISOString();
    const sessionsMock: assistantApi.ChatSessionSummary[] = [
      {
        id: 11,
        user_id: 2,
        asset_id: 1,
        title: "ABB Oil BDV Thread",
        message_count: 1,
        last_query: "Transformer oil BDV limit",
        created_at: nowIso,
        updated_at: nowIso,
      },
      {
        id: 12,
        user_id: 2,
        asset_id: null,
        title: "Siemens 8DA10 SF6 Check",
        message_count: 1,
        last_query: "8DA10 SF6 lockout pressure",
        created_at: nowIso,
        updated_at: nowIso,
      },
    ];

    vi.spyOn(assistantApi, "listChatSessions").mockResolvedValue(sessionsMock);
    const getDetailSpy = vi
      .spyOn(assistantApi, "getChatSessionDetail")
      .mockImplementation(async (sessionId: number) => ({
        ...sessionsMock.find((s) => s.id === sessionId)!,
        messages: [
          {
            id: sessionId * 10,
            user_id: 2,
            session_id: sessionId,
            asset_id: sessionId === 11 ? 1 : null,
            query:
              sessionId === 11
                ? "Transformer oil BDV limit"
                : "8DA10 SF6 lockout pressure",
            ai_response:
              sessionId === 11
                ? "Oil BDV should exceed 50 kV."
                : "SF6 lockout pressure is 0.38 MPa.",
            citations: [
              {
                document_name: "manual.pdf",
                manual_id: sessionId === 11 ? "ABB-01" : "SIE-01",
                manufacturer: sessionId === 11 ? "ABB" : "Siemens",
                asset_type: "Equipment",
                page_num: sessionId === 11 ? 23 : 48,
                similarity_score: 0.9,
                excerpt: "Verified excerpt",
                images: [],
              },
            ],
            is_grounded: true,
            max_similarity: 0.9,
            latency_ms: 45,
            timestamp: nowIso,
          },
        ],
      }));

    const renameSpy = vi
      .spyOn(assistantApi, "renameChatSession")
      .mockResolvedValue({
        ...sessionsMock[1],
        title: "Renamed SF6 Thread",
      });
    const deleteSpy = vi
      .spyOn(assistantApi, "deleteChatSession")
      .mockResolvedValue(undefined);

    render(<ChatWindow theme="dark" isOpen={true} />);

    // Auto-restores active session #11 on mount
    expect(
      await screen.findByText("Oil BDV should exceed 50 kV.")
    ).toBeInTheDocument();

    // Open History panel -> switch to saved session #12
    fireEvent.click(screen.getByTestId("toggle-history-btn"));
    expect(screen.getByTestId("chat-history-panel")).toBeInTheDocument();

    // Rename session #12
    fireEvent.click(screen.getByLabelText("Rename Siemens 8DA10 SF6 Check"));
    const titleInput = screen.getByLabelText("Edit chat title");
    fireEvent.change(titleInput, { target: { value: "Renamed SF6 Thread" } });
    fireEvent.click(screen.getByLabelText("Save chat title"));

    await waitFor(() => {
      expect(renameSpy).toHaveBeenCalledWith(12, "Renamed SF6 Thread");
    });

    // Click renamed session #12 -> loads its saved messages & citations
    fireEvent.click(screen.getByTestId("chat-session-item-12"));
    await waitFor(() => {
      expect(getDetailSpy).toHaveBeenCalledWith(12);
    });
    expect(
      await screen.findByText("SF6 lockout pressure is 0.38 MPa.")
    ).toBeInTheDocument();

    // Click New Chat -> clears conversation cleanly for a brand new thread
    fireEvent.click(screen.getByTestId("new-chat-btn"));
    expect(
      screen.queryByText("SF6 lockout pressure is 0.38 MPa.")
    ).not.toBeInTheDocument();
    expect(
      screen.getByText("Substation AI Maintenance Copilot")
    ).toBeInTheDocument();

    // Open History again and delete session #11
    fireEvent.click(screen.getByTestId("toggle-history-btn"));
    fireEvent.click(screen.getByLabelText("Delete ABB Oil BDV Thread"));
    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith(11);
    });
  });

  it("ChatWindow formats bold, inline code pills, bullet lists, and inline page citations cleanly", async () => {
    vi.spyOn(assistantApi, "queryAssistant").mockResolvedValue({
      log_id: 99,
      query: "What is oil BDV limit?",
      answer:
        "Transformer oil **BDV requirements** [Document: ABB_DIST_TRAFO_01.pdf | Page: 23]:\n\n* Standard test cell must exceed `50 kV (rms)`.\n* Recondition oil if strength drops below `30 kV (rms)`.",
      is_grounded: true,
      max_similarity: 0.88,
      asset_id: null,
      latency_ms: 42,
      timestamp: new Date().toISOString(),
      citations: [],
    });

    render(<ChatWindow theme="dark" />);
    fireEvent.change(screen.getByLabelText("Ask equipment manual question"), {
      target: { value: "What is oil BDV limit?" },
    });
    fireEvent.click(screen.getByLabelText("Send query"));

    const boldNode = await screen.findByText("BDV requirements");
    expect(boldNode.tagName).toBe("STRONG");
    expect(screen.getByText("50 kV (rms)").tagName).toBe("CODE");
    expect(screen.getByText("p.23")).toBeInTheDocument();
  });

  it("ChatWindow renders distinct badges for General Knowledge, Partially Supported, and Insufficient Evidence without showing a green badge", async () => {
    const querySpy = vi
      .spyOn(assistantApi, "queryAssistant")
      .mockResolvedValueOnce({
        log_id: 101,
        query: "What is the function of a Transformer?",
        answer:
          "General Engineering Knowledge (Not Verified by Manuals): Electromagnetic induction.",
        is_grounded: false,
        verification_status: "General Knowledge Answer",
        status_reason:
          "Available manuals focus on maintenance rather than operating principle.",
        max_similarity: 0.4,
        asset_id: null,
        latency_ms: 55,
        timestamp: new Date().toISOString(),
        citations: [],
      })
      .mockResolvedValueOnce({
        log_id: 102,
        query: "What is the difference between OLTC and OCTC?",
        answer: "Manual covers OCTC; general knowledge supplements OLTC.",
        is_grounded: false,
        verification_status: "Partially Supported",
        status_reason: "OCTC is cited in ABB manual; OLTC uses general context.",
        max_similarity: 0.78,
        asset_id: null,
        latency_ms: 60,
        timestamp: new Date().toISOString(),
        citations: [],
      })
      .mockResolvedValueOnce({
        log_id: 103,
        query: "Exact limit of undocumented model ZX-9000",
        answer:
          "The provided equipment manuals do not contain sufficient verified technical details.",
        is_grounded: false,
        verification_status: "Insufficient Evidence",
        status_reason: "Model ZX-9000 is not documented in manuals.",
        max_similarity: 0.25,
        asset_id: null,
        latency_ms: 35,
        timestamp: new Date().toISOString(),
        citations: [],
      });

    render(<ChatWindow theme="dark" />);
    const input = screen.getByLabelText("Ask equipment manual question");
    const sendBtn = screen.getByLabelText("Send query");

    fireEvent.change(input, {
      target: { value: "What is the function of a Transformer?" },
    });
    fireEvent.click(sendBtn);
    const gkBadge = await screen.findByText("General Knowledge (Unverified)");
    expect(gkBadge.closest("[data-testid='verification-status-badge']")?.className).not.toContain(
      "text-[#81C784]"
    );

    fireEvent.change(input, {
      target: { value: "What is the difference between OLTC and OCTC?" },
    });
    fireEvent.click(sendBtn);
    const partialBadge = await screen.findByText("Partially Supported");
    expect(partialBadge.closest("[data-testid='verification-status-badge']")?.className).not.toContain(
      "text-[#81C784]"
    );

    fireEvent.change(input, {
      target: { value: "Exact limit of undocumented model ZX-9000" },
    });
    fireEvent.click(sendBtn);
    const insuffBadge = await screen.findByText("Insufficient Evidence");
    expect(insuffBadge.closest("[data-testid='verification-status-badge']")?.className).not.toContain(
      "text-[#81C784]"
    );
    expect(querySpy).toHaveBeenCalledTimes(3);
  });
});
