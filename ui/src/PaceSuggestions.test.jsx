// @vitest-environment jsdom
/**
 * Component tests for the optional pace suggestions: calm wording, per-task
 * accept and dismiss, apply to all, and that a dismissal is remembered.
 */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import PaceSuggestions from "./PaceSuggestions.jsx";

const message =
  "You've tended to need about 20% more time than estimated on your assignments. Plan with that?";
const suggestions = [
  {
    task_id: "a",
    title: "Problem set 4",
    course: "MATH 101",
    from_minutes: 100,
    to_minutes: 120,
    revision: 3,
    percent: 20,
    message,
  },
  {
    task_id: "b",
    title: "Lab report",
    course: "CHEM 101",
    from_minutes: 60,
    to_minutes: 75,
    revision: 2,
    percent: 20,
    message,
  },
];
const feedback = { section: "", status: "", error: "" };

function show(props = {}) {
  const onApply = vi.fn().mockResolvedValue(undefined);
  render(
    <PaceSuggestions
      suggestions={suggestions}
      disabled={false}
      onApply={onApply}
      feedback={feedback}
      {...props}
    />,
  );
  return onApply;
}

beforeEach(() => localStorage.clear());
afterEach(cleanup);

describe("PaceSuggestions", () => {
  it("renders nothing without suggestions", () => {
    const { container } = render(
      <PaceSuggestions
        suggestions={[]}
        onApply={() => {}}
        feedback={feedback}
      />,
    );
    expect(container.querySelector(".pace")).toBeNull();
  });

  it("offers the suggestion calmly, with no alarming words", () => {
    show();
    const region = screen.getByRole("region", { name: /more room/i });
    expect(within(region).getByText(message)).toBeTruthy();
    expect(region.textContent).not.toMatch(/behind|late|slow|fail|!/i);
  });

  it("accepts one task with the estimate the student saw", async () => {
    const onApply = show();
    await userEvent.click(
      screen.getByRole("button", { name: "Use for Lab report" }),
    );
    expect(onApply).toHaveBeenCalledWith([
      { task_id: "b", from_minutes: 60, to_minutes: 75, revision: 2 },
    ]);
  });

  it("accepts every remaining task at once", async () => {
    const onApply = show();
    await userEvent.click(
      screen.getByRole("button", { name: "Use for all (2)" }),
    );
    expect(onApply).toHaveBeenCalledWith([
      { task_id: "a", from_minutes: 100, to_minutes: 120, revision: 3 },
      { task_id: "b", from_minutes: 60, to_minutes: 75, revision: 2 },
    ]);
  });

  it("dismisses one task and remembers it after a reload", async () => {
    show();
    await userEvent.click(
      screen.getByRole("button", { name: "Not now for Problem set 4" }),
    );
    expect(screen.queryByText("Problem set 4")).toBeNull();
    cleanup();
    show();
    expect(screen.queryByText("Problem set 4")).toBeNull();
    expect(screen.getByText("Lab report")).toBeTruthy();
  });

  it("moves focus to the next suggestion after Not now", async () => {
    show();
    await userEvent.click(
      screen.getByRole("button", { name: "Not now for Problem set 4" }),
    );
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Use for Lab report" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Not now for Lab report" }),
    );
    expect(document.activeElement).toBe(
      screen.getByText("Okay, your estimates stay as they are."),
    );
  });

  it("falls back to the previous suggestion when the last is dismissed", async () => {
    show();
    await userEvent.click(
      screen.getByRole("button", { name: "Not now for Lab report" }),
    );
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Use for Problem set 4" }),
    );
  });

  it("dismisses everything and then disappears", async () => {
    show();
    await userEvent.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("region")).toBeNull();
  });

  it("lets a changed suggestion come back after a dismissal", async () => {
    show();
    await userEvent.click(screen.getByRole("button", { name: "Not now" }));
    cleanup();
    show({
      suggestions: [{ ...suggestions[0], to_minutes: 130 }],
    });
    expect(screen.getByText("Problem set 4")).toBeTruthy();
  });

  it("locks the buttons while the page is busy", () => {
    show({ disabled: true });
    expect(
      screen.getByRole("button", { name: "Use for all (2)" }).disabled,
    ).toBe(true);
  });
});
