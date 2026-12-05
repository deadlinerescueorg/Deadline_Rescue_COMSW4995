/** Unit tests for review-list merging, de-duplication and the 30-task cap. */
import { describe, expect, it } from "vitest";
import {
  blankDraft,
  draftKey,
  MAX_REVIEW,
  mergeDrafts,
  mergeSummary,
  parseNotices,
  readSuggestion,
  withoutReader,
} from "./drafts.js";

const essay = {
  id: "a",
  title: "Essay",
  course: "HIST 1",
  due: "2026-12-01T17:00",
  source: "syllabus.pdf",
  excerpt: "Essay due Dec 1",
};

describe("mergeDrafts", () => {
  it("skips candidates identical to a draft under review", () => {
    const result = mergeDrafts([essay], [{ ...essay, id: "b", minutes: 60 }]);
    expect(result.drafts).toEqual([essay]);
    expect(result).toMatchObject({ added: 0, duplicates: 1, overflow: 0 });
  });

  it("keeps candidates that differ in any identifying field", () => {
    const result = mergeDrafts([essay], [{ ...essay, id: "b", due: "" }]);
    expect(result.drafts.map((d) => d.id)).toEqual(["a", "b"]);
  });

  it("skips a re-extracted candidate after the student edited its draft", () => {
    const [draft] = mergeDrafts([], [essay]).drafts;
    const edited = {
      ...draft,
      title: "History essay",
      due: "2026-12-02T09:00",
    };
    const result = mergeDrafts([edited], [{ ...essay, id: "b" }]);
    expect(result.drafts).toEqual([edited]);
    expect(result).toMatchObject({ added: 0, duplicates: 1 });
  });

  it("stops at the confirm batch limit and counts the rest", () => {
    const many = Array.from({ length: MAX_REVIEW + 2 }, (_, i) => ({
      ...essay,
      id: String(i),
      title: `Task ${i}`,
    }));
    const result = mergeDrafts([], many);
    expect(result.drafts).toHaveLength(MAX_REVIEW);
    expect(result.overflow).toBe(2);
  });

  it("ignores malformed candidates and fills in missing ids", () => {
    const result = mergeDrafts([], [null, "x", { ...essay, id: undefined }]);
    expect(result.drafts).toHaveLength(1);
    expect(result.drafts[0].id).toMatch(/^[0-9a-f-]{36}$/);
    expect(mergeDrafts([], undefined).added).toBe(0);
  });
});

describe("mergeSummary", () => {
  it("explains added, skipped and overflowing candidates", () => {
    expect(
      mergeSummary(
        { added: 2, duplicates: 1, overflow: 3 },
        "ready for review",
      ),
    ).toBe(
      "2 assignments ready for review. 1 already in your review list was " +
        "skipped. Review holds at most 30 assignments at a time, so 3 were " +
        "not added. Save these first, then add the rest.",
    );
    expect(
      mergeSummary({ added: 1, duplicates: 0, overflow: 0 }, "found"),
    ).toBe("1 assignment found.");
    expect(mergeSummary({ added: 0, duplicates: 0, overflow: 0 }, "x")).toBe(
      "",
    );
  });
});

describe("blankDraft", () => {
  it("creates distinct manual drafts", () => {
    const [a, b] = [blankDraft(), blankDraft()];
    expect(a.id).not.toBe(b.id);
    expect(draftKey(a)).toBe(draftKey(b));
    expect(a).toMatchObject({ priority: "normal", source: "Manual entry" });
  });
});

describe("parseNotices", () => {
  const notices = (init) => parseNotices(new Headers(init));

  it("says nothing for a normal parse", () => {
    expect(notices({ "X-Intake-Reader": "assistant" })).toEqual([]);
  });

  it("explains a fallback, with a reason where it helps", () => {
    const base =
      "The assistant couldn't read this, so the built-in reader was used.";
    expect(notices({ "X-Intake-Fallback": "timeout" })).toEqual([base]);
    expect(notices({ "X-Intake-Fallback": "rate_limited" })).toEqual([
      base,
      "The assistant is busy right now.",
    ]);
    expect(notices({ "X-Intake-Fallback": "key_rejected" })[1]).toBe(
      "Check your key in Settings → Assistant.",
    );
  });

  it("notes instruction-like text", () => {
    expect(notices({ "X-Intake-Flags": "instruction_like" })).toEqual([
      "Parts of this document read like instructions; they were treated as text only.",
    ]);
  });
});

describe("withoutReader", () => {
  it("drops only the display-only reader field", () => {
    expect(withoutReader({ id: "a", reader: "assistant", title: "T" })).toEqual(
      { id: "a", title: "T", kind: "assignment" },
    );
  });

  it("carries the student's kind and drops the kind suggestion", () => {
    const payload = withoutReader({
      id: "a",
      kind: "exam",
      kind_suggestion: { kind: "exam", word: "Midterm" },
    });
    expect(payload).toEqual({ id: "a", kind: "exam" });
    // A suggestion alone never changes the saved kind.
    expect(
      withoutReader({
        id: "b",
        kind_suggestion: { kind: "exam", word: "Quiz" },
      }).kind,
    ).toBe("assignment");
  });

  it("starts manual drafts as assignments", () => {
    expect(blankDraft().kind).toBe("assignment");
  });
});

describe("readSuggestion", () => {
  it("reads a datetime and a date, and rejects anything else", () => {
    expect(readSuggestion("2026-11-29T17:00")).toEqual({
      value: "2026-11-29T17:00",
      label: "Nov 29, 2026",
      hasTime: true,
    });
    expect(readSuggestion("2027-01-08")).toEqual({
      value: "2027-01-08T23:59",
      label: "Jan 8, 2027",
      hasTime: false,
    });
    expect(readSuggestion("")).toBeNull();
    expect(readSuggestion("2026-02-30")).toBeNull();
    expect(readSuggestion(undefined)).toBeNull();
  });
});
