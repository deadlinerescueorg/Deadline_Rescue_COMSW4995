// @vitest-environment jsdom
/** Unit tests for the offline state store and banner wording. */
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  CACHED_AT_HEADER,
  getOfflineState,
  noteResponse,
  offlineMessage,
  resetOffline,
  subscribeOffline,
  writesBlocked,
} from "./offline.js";

afterEach(() => resetOffline(true));

const stored = (at) => ({
  headers: new Headers({ [CACHED_AT_HEADER]: String(at) }),
});

describe("offline state", () => {
  it("starts online and unblocked", () => {
    expect(writesBlocked(getOfflineState())).toBe(false);
  });

  it("goes offline and back with the browser events", () => {
    window.dispatchEvent(new Event("offline"));
    expect(getOfflineState().offline).toBe(true);
    expect(writesBlocked(getOfflineState())).toBe(true);
    window.dispatchEvent(new Event("online"));
    expect(getOfflineState().offline).toBe(false);
  });

  it("treats a response from the stored copy as offline and stale", () => {
    noteResponse(stored(1_000));
    expect(getOfflineState()).toEqual({
      offline: true,
      stale: true,
      asOf: 1_000,
    });
  });

  it("dates the plan by the oldest stored answer", () => {
    noteResponse(stored(5_000));
    noteResponse(stored(2_000));
    noteResponse(stored(9_000));
    expect(getOfflineState().asOf).toBe(2_000);
  });

  it("keeps writes blocked after reconnecting until the page reloads", () => {
    noteResponse(stored(1_000));
    window.dispatchEvent(new Event("online"));
    expect(getOfflineState().offline).toBe(false);
    expect(writesBlocked(getOfflineState())).toBe(true);
  });

  it("ignores fresh responses and ones without headers", () => {
    noteResponse({ headers: new Headers() });
    noteResponse({});
    noteResponse(undefined);
    expect(writesBlocked(getOfflineState())).toBe(false);
  });

  it("notifies subscribers only when something changes", () => {
    const listener = vi.fn();
    const stop = subscribeOffline(listener);
    window.dispatchEvent(new Event("online"));
    expect(listener).not.toHaveBeenCalled();
    window.dispatchEvent(new Event("offline"));
    expect(listener).toHaveBeenCalledTimes(1);
    stop();
    window.dispatchEvent(new Event("online"));
    expect(listener).toHaveBeenCalledTimes(1);
  });
});

describe("offlineMessage", () => {
  it("says nothing when online", () => {
    expect(offlineMessage({ offline: false, stale: false, asOf: null })).toBe(
      "",
    );
  });

  it("names the time the plan was saved", () => {
    const asOf = new Date(2026, 11, 7, 9, 40).getTime();
    const text = offlineMessage({ offline: true, stale: true, asOf }, "en-US");
    expect(text).toMatch(
      /^You're offline — here's your plan as of 9:40\sAM\. Changes will need a connection\.$/,
    );
  });

  it("still reassures when the time is unknown", () => {
    expect(offlineMessage({ offline: true, stale: false, asOf: null })).toBe(
      "You're offline — here's your last saved plan. Changes will need a connection.",
    );
  });

  it("offers a refresh once back online on a stored copy", () => {
    expect(offlineMessage({ offline: false, stale: true, asOf: 1 })).toBe(
      "You're back online. Refresh to see your latest plan.",
    );
  });
});
