// @vitest-environment jsdom
/** Review screen: a priority suggested from the syllabus's grade weights. */
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import ReviewDrafts from "./ReviewDrafts.jsx";

const SUGGESTION = {
  priority: "high",
  category: "Final project",
  percent: 40,
  items: 1,
  per_item: 40,
  quote: "Final project 40%",
  page: 2,
};

function draft(overrides = {}) {
  return {
    id: "d1",
    title: "Final Project Report",
    course: "CS 101",
    due: "2026-12-18T17:00",
    minutes: 120,
    priority: "normal",
    source: "syllabus.pdf",
    page: 2,
    excerpt: "Final Project Report due Dec 18, 2026 at 5 PM",
    note: "",
    reader: "built-in",
    ...overrides,
  };
}

function show(drafts, handlers = {}) {
  const props = {
    drafts,
    onEdit: vi.fn(),
    onDiscard: vi.fn(),
    onAdd: vi.fn(),
    onConfirm: vi.fn(),
    ...handlers,
  };
  render(<ReviewDrafts {...props} />);
  return props;
}

afterEach(cleanup);

describe("suggested exam kind", () => {
  const KIND = { kind: "exam", word: "Midterm" };

  it("shows the suggestion and leaves the kind alone until clicked", () => {
    const props = show([
      draft({ title: "Midterm", kind: "assignment", kind_suggestion: KIND }),
    ]);
    expect(screen.getByText("Looks like an exam (“Midterm”)")).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "Exam or quiz" }).checked).toBe(
      false,
    );
    expect(props.onEdit).not.toHaveBeenCalled();
  });

  it("marks the draft as an exam when the student presses the button", async () => {
    const props = show([draft({ kind: "assignment", kind_suggestion: KIND })]);
    await userEvent.click(
      screen.getByRole("button", { name: "Mark assignment 1 as an exam" }),
    );
    expect(props.onEdit).toHaveBeenCalledWith("d1", "kind", "exam");
  });

  it("lets the student tick the checkbox without a suggestion", async () => {
    const props = show([draft()]);
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Exam or quiz" }),
    );
    expect(props.onEdit).toHaveBeenCalledWith("d1", "kind", "exam");
  });

  it("offers no button once it is an exam, or for a malformed hint", () => {
    show([
      draft({ kind: "exam", kind_suggestion: KIND }),
      draft({ id: "d2", kind_suggestion: { kind: "exam" } }),
    ]);
    expect(screen.queryByRole("button", { name: /as an exam/ })).toBeNull();
    expect(screen.queryByText(/Looks like an exam/)).toBeNull();
  });
});

describe("suggested priority", () => {
  it("shows the suggestion with its source quote and page", () => {
    show([draft({ priority_suggestion: SUGGESTION })]);
    expect(
      screen.getByText(
        "Suggested: High priority — “Final project 40%” (syllabus.pdf, page 2)",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Final project: 40% of the grade.")).toBeTruthy();
  });

  it("never applies it without a click", () => {
    const props = show([draft({ priority_suggestion: SUGGESTION })]);
    expect(screen.getByRole("radio", { name: "Normal" }).checked).toBe(true);
    expect(screen.getByRole("radio", { name: "High" }).checked).toBe(false);
    expect(props.onEdit).not.toHaveBeenCalled();
  });

  it("applies it when the student presses the button", async () => {
    const props = show([draft({ priority_suggestion: SUGGESTION })]);
    await userEvent.click(
      screen.getByRole("button", {
        name: "Use High priority for assignment 1",
      }),
    );
    expect(props.onEdit).toHaveBeenCalledWith("d1", "priority", "high");
  });

  it("lets the student keep a different priority", async () => {
    const props = show([draft({ priority_suggestion: SUGGESTION })]);
    await userEvent.click(screen.getByRole("radio", { name: "Low" }));
    expect(props.onEdit).toHaveBeenCalledWith("d1", "priority", "low");
    expect(props.onEdit).toHaveBeenCalledTimes(1);
  });

  it("offers no button once the choice already matches", () => {
    show([draft({ priority: "high", priority_suggestion: SUGGESTION })]);
    expect(screen.getByText(/Suggested: High priority/)).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: /Use High priority/ }),
    ).toBeNull();
  });

  it("explains a share across several assignments", () => {
    show([
      draft({
        title: "Problem Set 1",
        priority_suggestion: {
          priority: "normal",
          category: "Problem sets",
          percent: 30,
          items: 5,
          per_item: 6,
          quote: "Problem sets 30%",
          page: 1,
        },
      }),
    ]);
    expect(
      screen.getByText(
        "Problem sets: 30% of the grade, split across 5 assignments (6% each).",
      ),
    ).toBeTruthy();
  });

  it("names pasted text without a page", () => {
    show([
      draft({
        source: "Pasted instructions",
        priority_suggestion: { ...SUGGESTION, page: 1 },
      }),
    ]);
    expect(
      screen.getByText(
        "Suggested: High priority — “Final project 40%” (pasted text)",
      ),
    ).toBeTruthy();
  });

  it("shows nothing for a draft without a suggestion", () => {
    show([draft()]);
    expect(screen.queryByText(/Suggested:/)).toBeNull();
  });

  it("ignores a malformed suggestion", () => {
    show([draft({ priority_suggestion: { priority: "urgent", quote: 3 } })]);
    expect(screen.queryByText(/Suggested:/)).toBeNull();
  });
});
