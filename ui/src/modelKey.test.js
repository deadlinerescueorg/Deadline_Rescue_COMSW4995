// @vitest-environment jsdom
/** Tests for the browser-side model key store. */
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  CHANGE_EVENT,
  forgetModelKey,
  isRemembered,
  loadModelKey,
  saveModelKey,
  STORAGE_KEY,
} from "./modelKey.js";

const ENTRY = {
  provider: "gemini",
  model: "gemini-3-flash-preview",
  key: "SENTINEL-ui-key-0000",
};

afterEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});

describe("modelKey", () => {
  it("keeps the key in sessionStorage by default", () => {
    saveModelKey(ENTRY);
    expect(sessionStorage.getItem(STORAGE_KEY)).toContain(ENTRY.key);
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(loadModelKey()).toEqual(ENTRY);
    expect(isRemembered()).toBe(false);
  });

  it("moves to localStorage when remembered, leaving one copy", () => {
    saveModelKey(ENTRY);
    saveModelKey(ENTRY, { remember: true });
    expect(localStorage.getItem(STORAGE_KEY)).toContain(ENTRY.key);
    expect(sessionStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(isRemembered()).toBe(true);
    saveModelKey(ENTRY, { remember: false });
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(sessionStorage.getItem(STORAGE_KEY)).not.toBeNull();
  });

  it("forgets from both stores and announces every change", () => {
    const listener = vi.fn();
    window.addEventListener(CHANGE_EVENT, listener);
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(ENTRY));
    localStorage.setItem(STORAGE_KEY, JSON.stringify(ENTRY));
    forgetModelKey();
    expect(loadModelKey()).toBeNull();
    expect(sessionStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener(CHANGE_EVENT, listener);
  });

  it("ignores unknown providers, bad JSON and incomplete entries", () => {
    for (const bad of [
      "not json",
      JSON.stringify({ ...ENTRY, provider: "other" }),
      JSON.stringify({ ...ENTRY, key: "" }),
      JSON.stringify({ ...ENTRY, model: 3 }),
      "null",
    ]) {
      sessionStorage.setItem(STORAGE_KEY, bad);
      expect(loadModelKey()).toBeNull();
    }
  });

  it("refuses to save an empty key", () => {
    expect(() => saveModelKey({ ...ENTRY, key: "  " })).toThrow();
  });
});
