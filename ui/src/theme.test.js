// @vitest-environment jsdom
/**
 * Tests for the saved appearance (light/dark mode and colour palette) and for
 * `public/theme-init.js`, the tiny script that applies it before first paint.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  applyTheme,
  DEFAULT_THEME,
  MODES,
  PALETTES,
  readTheme,
  saveTheme,
  THEME_COLORS,
  THEME_KEY,
} from "./theme.js";

// Vitest runs from ui/; jsdom's import.meta.url is not a file URL.
const INIT_SCRIPT = readFileSync(
  join(process.cwd(), "public", "theme-init.js"),
  "utf8",
);

/** Run the pre-paint script the way the browser does: once, globally. */
function runInitScript() {
  new Function(INIT_SCRIPT)();
}

const root = document.documentElement;

afterEach(() => {
  localStorage.clear();
  root.removeAttribute("data-theme");
  root.removeAttribute("data-palette");
  vi.restoreAllMocks();
});

describe("theme choices", () => {
  it("offers system, light and dark, and four named palettes with green first", () => {
    expect(MODES.map((m) => m.id)).toEqual(["system", "light", "dark"]);
    expect(PALETTES.map((p) => [p.id, p.label])).toEqual([
      ["green", "Green"],
      ["blue", "Blue"],
      ["purple", "Purple"],
      ["pink", "Pink"],
    ]);
    expect(DEFAULT_THEME).toEqual({ mode: "system", palette: "green" });
  });
});

describe("readTheme and saveTheme", () => {
  it("defaults to matching the system in green", () => {
    expect(readTheme()).toEqual(DEFAULT_THEME);
  });

  it("round-trips a saved choice through localStorage", () => {
    saveTheme({ mode: "dark", palette: "purple" });
    expect(JSON.parse(localStorage.getItem(THEME_KEY))).toEqual({
      mode: "dark",
      palette: "purple",
    });
    expect(readTheme()).toEqual({ mode: "dark", palette: "purple" });
  });

  it("ignores unknown or malformed values field by field", () => {
    localStorage.setItem(
      THEME_KEY,
      JSON.stringify({ mode: "neon", palette: "blue" }),
    );
    expect(readTheme()).toEqual({ mode: "system", palette: "blue" });
    localStorage.setItem(THEME_KEY, "{not json");
    expect(readTheme()).toEqual(DEFAULT_THEME);
  });

  it("falls back to the default when storage is unavailable", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(readTheme()).toEqual(DEFAULT_THEME);
    expect(() => saveTheme({ mode: "light", palette: "pink" })).not.toThrow();
  });
});

describe("applyTheme", () => {
  it("sets the mode and palette attributes on <html>", () => {
    applyTheme({ mode: "light", palette: "blue" });
    expect(root.dataset.theme).toBe("light");
    expect(root.dataset.palette).toBe("blue");
  });
});

describe("the browser theme-color meta tags", () => {
  /** Install the light/dark pair index.html ships and return its two tags. */
  function installMetas() {
    document.head.innerHTML = `
      <meta name="theme-color" content="#e9f0ec" media="(prefers-color-scheme: light)" />
      <meta name="theme-color" content="#111c18" media="(prefers-color-scheme: dark)" />`;
    const [light, dark] = document.head.querySelectorAll(
      'meta[name="theme-color"]',
    );
    return { light, dark };
  }

  afterEach(() => {
    document.head.innerHTML = "";
  });

  it("gives every palette a light and a dark colour", () => {
    for (const palette of PALETTES) {
      expect(THEME_COLORS[palette.id].light).toMatch(/^#[0-9a-f]{6}$/);
      expect(THEME_COLORS[palette.id].dark).toMatch(/^#[0-9a-f]{6}$/);
    }
  });

  it("follows the system per tag when the mode is system", () => {
    const { light, dark } = installMetas();
    applyTheme({ mode: "system", palette: "blue" });
    expect(light.content).toBe(THEME_COLORS.blue.light);
    expect(dark.content).toBe(THEME_COLORS.blue.dark);
  });

  it("uses one colour for both tags when a mode is pinned", () => {
    const { light, dark } = installMetas();
    applyTheme({ mode: "dark", palette: "purple" });
    expect(light.content).toBe(THEME_COLORS.purple.dark);
    expect(dark.content).toBe(THEME_COLORS.purple.dark);
    applyTheme({ mode: "light", palette: "pink" });
    expect(light.content).toBe(THEME_COLORS.pink.light);
    expect(dark.content).toBe(THEME_COLORS.pink.light);
  });

  it("is set by theme-init.js at first paint, in step with theme.js", () => {
    for (const mode of MODES) {
      for (const palette of PALETTES) {
        const { light, dark } = installMetas();
        saveTheme({ mode: mode.id, palette: palette.id });
        runInitScript();
        const expected = installMetas();
        applyTheme({ mode: mode.id, palette: palette.id });
        expect([light.content, dark.content]).toEqual([
          expected.light.content,
          expected.dark.content,
        ]);
      }
    }
  });
});

describe("theme-init.js (before first paint)", () => {
  it("applies the default when nothing is saved", () => {
    runInitScript();
    expect(root.dataset.theme).toBe("system");
    expect(root.dataset.palette).toBe("green");
  });

  it("accepts exactly the modes and palettes the settings offer", () => {
    for (const mode of MODES) {
      for (const palette of PALETTES) {
        saveTheme({ mode: mode.id, palette: palette.id });
        runInitScript();
        expect([root.dataset.theme, root.dataset.palette]).toEqual([
          mode.id,
          palette.id,
        ]);
      }
    }
  });

  it("ignores junk and survives blocked storage", () => {
    localStorage.setItem(
      THEME_KEY,
      JSON.stringify({ mode: "x", palette: "<b>" }),
    );
    runInitScript();
    expect(root.dataset.theme).toBe("system");
    expect(root.dataset.palette).toBe("green");
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(runInitScript).not.toThrow();
  });
});
