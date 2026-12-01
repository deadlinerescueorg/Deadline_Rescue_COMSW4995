// @vitest-environment jsdom
/** Tests for committing the planning window and its zone suggestions. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import PlanningWindow from "./PlanningWindow.jsx";

afterEach(cleanup);

function renderWindow(props = {}) {
  const handlers = { onTimeZone: vi.fn(), onStartDate: vi.fn() };
  const view = render(
    <PlanningWindow
      timeZone="America/New_York"
      startDate="2026-11-25"
      {...handlers}
      {...props}
    />,
  );
  return { ...handlers, ...view };
}

describe("PlanningWindow", () => {
  it("builds the zone suggestions only once the field is focused", async () => {
    renderWindow();
    expect(document.querySelectorAll("datalist option")).toHaveLength(0);
    await userEvent.click(screen.getByLabelText("Workspace time zone"));
    const options = [...document.querySelectorAll("datalist option")];
    expect(options.length).toBeGreaterThan(100);
    expect(options.map((o) => o.value)).toContain("Europe/Rome");
  });

  it("commits a listed zone at once and ignores half-typed text", async () => {
    const { onTimeZone } = renderWindow();
    const zone = screen.getByLabelText("Workspace time zone");
    await userEvent.clear(zone);
    await userEvent.type(zone, "Europe/Ro");
    expect(onTimeZone).not.toHaveBeenCalled();
    await userEvent.type(zone, "me");
    expect(onTimeZone).toHaveBeenCalledWith("Europe/Rome");
  });

  it("commits an alias on blur and keeps the old zone for unknown text", async () => {
    const { onTimeZone } = renderWindow();
    const zone = screen.getByLabelText("Workspace time zone");
    fireEvent.change(zone, { target: { value: "Nowhere/Place" } });
    fireEvent.blur(zone);
    expect(onTimeZone).not.toHaveBeenCalled();
    expect(zone.getAttribute("aria-invalid")).toBe("true");
    expect(
      screen.getByText(/Still planning in America\/New_York/),
    ).toBeTruthy();
    fireEvent.change(zone, { target: { value: "UTC" } });
    fireEvent.blur(zone);
    expect(onTimeZone).toHaveBeenCalledWith("UTC");
  });

  it("follows a zone changed elsewhere and reports date changes", () => {
    const { onStartDate, rerender } = renderWindow();
    rerender(
      <PlanningWindow
        timeZone="Asia/Tokyo"
        startDate="2026-11-25"
        onTimeZone={vi.fn()}
        onStartDate={onStartDate}
      />,
    );
    expect(screen.getByLabelText("Workspace time zone").value).toBe(
      "Asia/Tokyo",
    );
    fireEvent.change(screen.getByLabelText("First day of the 14-day window"), {
      target: { value: "2026-12-01" },
    });
    expect(onStartDate).toHaveBeenCalledWith("2026-12-01");
  });

  it("commits only complete dates and restores the day on blur", () => {
    const { onStartDate } = renderWindow();
    const day = screen.getByLabelText("First day of the 14-day window");
    // Typing a year digit by digit passes through implausible years.
    for (const value of ["", "0002-12-01", "0020-12-01", "0202-12-01"])
      fireEvent.change(day, { target: { value } });
    expect(onStartDate).not.toHaveBeenCalled();
    fireEvent.blur(day);
    expect(day.value).toBe("2026-11-25");
    fireEvent.change(day, { target: { value: "2027-12-01" } });
    expect(onStartDate).toHaveBeenCalledExactlyOnceWith("2027-12-01");
  });

  it("locks both fields while the page is busy", () => {
    renderWindow({ disabled: true });
    // The fieldset disables its controls; the inputs' own flag stays false.
    for (const name of [
      "Workspace time zone",
      "First day of the 14-day window",
    ])
      expect(screen.getByLabelText(name).matches(":disabled")).toBe(true);
  });
});
