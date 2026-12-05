// @vitest-environment jsdom
/** Tests for the Settings → Appearance mode and colour pickers. */
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import AppearanceSettings from "./AppearanceSettings.jsx";
import { THEME_KEY } from "./theme.js";

const root = document.documentElement;

afterEach(() => {
  cleanup();
  localStorage.clear();
  root.removeAttribute("data-theme");
  root.removeAttribute("data-palette");
});

/** Each choice is a native radio group: a fieldset named by its legend. */
function groups() {
  return {
    mode: screen.getByRole("group", { name: "Mode" }),
    colour: screen.getByRole("group", { name: "Colour" }),
  };
}

describe("AppearanceSettings", () => {
  it("offers labelled radio groups that start on Match system and Green", () => {
    render(<AppearanceSettings />);
    expect(screen.getByRole("heading", { name: "Appearance" })).toBeTruthy();
    const { mode, colour } = groups();
    expect(
      within(mode)
        .getAllByRole("radio")
        .map((r) => r.labels[0].textContent),
    ).toEqual(["Match system", "Light", "Dark"]);
    expect(
      within(mode).getByRole("radio", { name: "Match system" }).checked,
    ).toBe(true);
    expect(
      within(colour)
        .getAllByRole("radio")
        .map((r) => r.labels[0].textContent),
    ).toEqual(["Green", "Blue", "Purple", "Pink"]);
    expect(within(colour).getByRole("radio", { name: "Green" }).checked).toBe(
      true,
    );
  });

  it("applies and remembers a choice right away", async () => {
    const user = userEvent.setup();
    render(<AppearanceSettings />);
    const { mode, colour } = groups();
    await user.click(within(mode).getByRole("radio", { name: "Dark" }));
    await user.click(within(colour).getByRole("radio", { name: "Purple" }));
    expect(root.dataset.theme).toBe("dark");
    expect(root.dataset.palette).toBe("purple");
    expect(JSON.parse(localStorage.getItem(THEME_KEY))).toEqual({
      mode: "dark",
      palette: "purple",
    });
  });

  it("starts on the saved choice", () => {
    localStorage.setItem(
      THEME_KEY,
      JSON.stringify({ mode: "light", palette: "pink" }),
    );
    render(<AppearanceSettings />);
    const { mode, colour } = groups();
    expect(within(mode).getByRole("radio", { name: "Light" }).checked).toBe(
      true,
    );
    expect(within(colour).getByRole("radio", { name: "Pink" }).checked).toBe(
      true,
    );
  });

  it("works from the keyboard with arrow keys", async () => {
    const user = userEvent.setup();
    render(<AppearanceSettings />);
    const { colour } = groups();
    within(colour).getByRole("radio", { name: "Green" }).focus();
    await user.keyboard("{ArrowRight}");
    expect(within(colour).getByRole("radio", { name: "Blue" }).checked).toBe(
      true,
    );
    expect(root.dataset.palette).toBe("blue");
  });
});
