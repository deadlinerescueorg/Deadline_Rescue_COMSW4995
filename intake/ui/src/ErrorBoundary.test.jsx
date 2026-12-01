// @vitest-environment jsdom
/** Tests that a crashing panel shows a fallback instead of blanking the page. */
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import ErrorBoundary from "./ErrorBoundary.jsx";

let explode = true;

/** Throws while `explode` is set, like a panel fed a malformed reply. */
function Fragile() {
  if (explode) throw Error("boom");
  return <p>Recovered</p>;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  explode = true;
});

describe("ErrorBoundary", () => {
  it("keeps sibling panels visible when one panel throws", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <>
        <ErrorBoundary name="the schedule">
          <Fragile />
        </ErrorBoundary>
        <ErrorBoundary name="the assistant">
          <p>Assistant is fine</p>
        </ErrorBoundary>
      </>,
    );

    expect(screen.getByRole("alert").textContent).toContain(
      "Something went wrong in the schedule",
    );
    expect(screen.getByText("Assistant is fine")).toBeTruthy();
    expect(log).toHaveBeenCalled();
  });

  it("offers a reload and an in-place retry", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    render(
      <ErrorBoundary name="the schedule">
        <Fragile />
      </ErrorBoundary>,
    );

    await userEvent.click(screen.getByRole("button", { name: "Reload page" }));
    expect(reload).toHaveBeenCalledTimes(1);

    explode = false;
    await userEvent.click(
      screen.getByRole("button", { name: "Try again without reloading" }),
    );
    expect(screen.getByText("Recovered")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
