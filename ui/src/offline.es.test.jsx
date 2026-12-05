// @vitest-environment jsdom
/** Spanish tests for the offline banner and its 24-hour time. */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { saveLanguagePreference } from "./i18n/language.js";
import OfflineBanner from "./OfflineBanner.jsx";
import {
  CACHED_AT_HEADER,
  noteResponse,
  offlineMessage,
  offlineReason,
  resetOffline,
} from "./offline.js";

beforeEach(() => saveLanguagePreference("es"));
afterEach(() => {
  cleanup();
  resetOffline(true);
  localStorage.clear();
  saveLanguagePreference("auto");
});

describe("offline text in Spanish", () => {
  it("shows the saved time on a 24-hour clock", () => {
    const asOf = new Date(2026, 11, 7, 16, 40).getTime();
    const text = offlineMessage({ offline: true, stale: true, asOf });
    expect(text).toContain("16:40");
    expect(text).not.toMatch(/\b[AP]M\b|offline/);
    expect(text).toMatch(/^Estás sin conexión\./);
  });

  it("reassures when the time is unknown and when back online", () => {
    expect(offlineMessage({ offline: true, stale: false, asOf: null })).toMatch(
      /último plan guardado/,
    );
    expect(offlineMessage({ offline: false, stale: true, asOf: 1 })).toMatch(
      /volviste a tener conexión/,
    );
    expect(offlineReason()).toMatch(/necesitas conexión/);
  });

  it("renders the banner with a Spanish refresh button", () => {
    render(<OfflineBanner />);
    act(() => {
      noteResponse({ headers: new Headers({ [CACHED_AT_HEADER]: "1000" }) });
    });
    expect(screen.getByRole("status").textContent).toContain("sin conexión");
    expect(screen.getByRole("button", { name: "Actualizar" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Refresh" })).toBeNull();
  });
});
