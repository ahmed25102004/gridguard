import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardProvider } from "../DashboardContext";
import { DashboardShell } from "../DashboardShell";
import * as authApi from "../../../lib/api/auth";

const pushMock = vi.fn();

vi.mock("next/navigation", () => ({
  usePathname: () => "/assets",
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
}));

vi.mock("next/dynamic", () => ({
  default: () => () => null,
}));

describe("DashboardShell User Profile Menu", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    pushMock.mockClear();
  });

  it("loads authenticated user initials, opens profile dropdown, and signs out cleanly", async () => {
    localStorage.setItem("access_token", "valid-jwt");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue({
      id: 7,
      email: "karim.hassan@gridguard.io",
      full_name: "Karim Hassan",
      is_active: true,
      role: "Engineer",
      permissions: ["assets:read"],
    });
    const logoutSpy = vi.spyOn(authApi, "logout").mockImplementation(() => {
      localStorage.removeItem("access_token");
    });

    render(
      <DashboardProvider>
        <DashboardShell>
          <div>Dashboard Content</div>
        </DashboardShell>
      </DashboardProvider>
    );

    const profileBtn = await screen.findByTestId("profile-menu-btn");
    await waitFor(() => {
      expect(profileBtn).toHaveTextContent("KH");
    });

    fireEvent.click(profileBtn);
    const dropdown = screen.getByTestId("profile-menu-dropdown");
    expect(dropdown).toHaveTextContent("Karim Hassan");
    expect(dropdown).toHaveTextContent("karim.hassan@gridguard.io");
    expect(dropdown).toHaveTextContent("Engineer");

    fireEvent.click(screen.getByTestId("profile-sign-out-btn"));
    expect(logoutSpy).toHaveBeenCalledTimes(1);
    expect(pushMock).toHaveBeenCalledWith("/login");
  });
});
