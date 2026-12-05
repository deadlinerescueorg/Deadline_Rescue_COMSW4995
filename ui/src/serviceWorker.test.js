// @vitest-environment jsdom
/** Unit tests for service worker registration rules and workspace scope. */
import { afterEach, describe, expect, it } from "vitest";
import {
  SCOPE_KEY,
  clearOfflineData,
  shouldRegister,
  workspaceScope,
} from "./serviceWorker.js";

afterEach(() => localStorage.clear());

describe("shouldRegister", () => {
  it("registers only in production builds with worker support", () => {
    const supported = { serviceWorker: {} };
    expect(shouldRegister(true, supported)).toBe(true);
    expect(shouldRegister(false, supported)).toBe(false);
    expect(shouldRegister(true, {})).toBe(false);
    expect(shouldRegister(true, undefined)).toBe(false);
  });

  it("does not register in the test (non-production) build", () => {
    expect(import.meta.env.PROD).toBe(false);
  });
});

describe("workspaceScope", () => {
  it("creates one id and keeps it", () => {
    const first = workspaceScope();
    expect(first).toMatch(/^[0-9a-f-]{36}$/);
    expect(localStorage.getItem(SCOPE_KEY)).toBe(first);
    expect(workspaceScope()).toBe(first);
  });

  it("rotates to a new id after the data is cleared", async () => {
    const first = workspaceScope();
    await clearOfflineData();
    expect(localStorage.getItem(SCOPE_KEY)).toBeNull();
    expect(workspaceScope()).not.toBe(first);
  });

  it("gives a fresh id each time when storage is blocked", () => {
    const blocked = {
      getItem() {
        throw new Error("blocked");
      },
      setItem() {
        throw new Error("blocked");
      },
    };
    expect(workspaceScope(blocked)).not.toBe(workspaceScope(blocked));
  });
});
