// @vitest-environment jsdom
/** Component tests for the offline banner. */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import OfflineBanner from "./OfflineBanner.jsx";
import { CACHED_AT_HEADER, noteResponse, resetOffline } from "./offline.js";

afterEach(() => {
  cleanup();
  resetOffline(true);
});

describe("OfflineBanner", () => {
  it("is absent while online", () => {
    render(<OfflineBanner />);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("calmly explains the offline plan and that changes need a connection", () => {
    render(<OfflineBanner />);
    const savedAt = new Date(2026, 11, 7, 9, 40).getTime();
    act(() => {
      noteResponse({
        headers: new Headers({ [CACHED_AT_HEADER]: String(savedAt) }),
      });
    });
    const banner = screen.getByRole("status");
    expect(banner.textContent).toMatch(
      /^You're offline — here's your plan as of \d{1,2}:40\s?[AP]M\. Changes will need a connection\./,
    );
    // A stored copy can always be refreshed once the server answers again.
    expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy();
  });

  it("appears when the browser goes offline, then offers a refresh on return", () => {
    render(<OfflineBanner />);
    act(() => {
      window.dispatchEvent(new Event("offline"));
    });
    expect(screen.getByRole("status").textContent).toContain("You're offline");
    act(() => {
      noteResponse({ headers: new Headers({ [CACHED_AT_HEADER]: "1000" }) });
      window.dispatchEvent(new Event("online"));
    });
    expect(screen.getByRole("status").textContent).toContain("back online");
    expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy();
  });
});
