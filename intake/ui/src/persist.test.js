// @vitest-environment jsdom
/** Unit tests for keeping the review list across reloads. */
import { afterEach, describe, expect, it, vi } from "vitest";
import { loadReview, REVIEW_KEY, saveReview } from "./persist.js";

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("review persistence", () => {
  it("round-trips drafts and removes the key when the list is empty", () => {
    saveReview([{ id: "a", title: "Essay" }]);
    expect(loadReview()).toEqual([{ id: "a", title: "Essay" }]);
    saveReview([]);
    expect(localStorage.getItem(REVIEW_KEY)).toBeNull();
    expect(loadReview()).toEqual([]);
  });

  it("ignores malformed or foreign data", () => {
    localStorage.setItem(REVIEW_KEY, "{not json");
    expect(loadReview()).toEqual([]);
    localStorage.setItem(REVIEW_KEY, JSON.stringify({ id: "a" }));
    expect(loadReview()).toEqual([]);
    localStorage.setItem(
      REVIEW_KEY,
      JSON.stringify([null, 3, { title: "no id" }, { id: "ok" }]),
    );
    expect(loadReview()).toEqual([{ id: "ok" }]);
  });

  it("keeps working when storage refuses writes", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Quota exceeded", "QuotaExceededError");
    });
    expect(() => saveReview([{ id: "a" }])).not.toThrow();
  });
});
