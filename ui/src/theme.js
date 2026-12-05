/**
 * The student's appearance choice: a light/dark mode and a colour palette.
 *
 * Stored as one JSON object `{mode, palette}` under `THEME_KEY` in
 * localStorage, and applied as `data-theme` and `data-palette` attributes on
 * `<html>`. `style.css` reads them: `data-theme` sets `color-scheme` (so every
 * `light-dark()` token picks its side), and `data-palette` swaps the accent
 * and surface tokens. "system" leaves the mode to `prefers-color-scheme`.
 *
 * `public/theme-init.js` applies the saved choice before first paint and must
 * accept the same ids as `MODES` and `PALETTES` (theme.test.js checks it).
 */
import { t } from "./i18n/index.js";

export const THEME_KEY = "deadline-rescue:theme";

/**
 * One choice in a list: a stable `id` and a `label` in the current language.
 * `label` is a getter, so it is translated each time it is read, never once
 * at import.
 */
function choice(id, labelKey) {
  return {
    id,
    get label() {
      return t(labelKey);
    },
  };
}

/** Light/dark modes, in the order Settings shows them. */
export const MODES = [
  choice("system", "appearance.mode.system"),
  choice("light", "appearance.mode.light"),
  choice("dark", "appearance.mode.dark"),
];

/** Colour palettes, in the order Settings shows them; Green is the default. */
export const PALETTES = [
  choice("green", "appearance.palette.green"),
  choice("blue", "appearance.palette.blue"),
  choice("purple", "appearance.palette.purple"),
  choice("pink", "appearance.palette.pink"),
];

/** @typedef {{mode: string, palette: string}} Theme */

/** @type {Theme} */
export const DEFAULT_THEME = Object.freeze({
  mode: "system",
  palette: "green",
});

const known = (list, id) => list.some((item) => item.id === id);

/**
 * Read the saved theme, keeping each field only if it is a known choice.
 * @returns {Theme}
 */
export function readTheme() {
  let saved = null;
  try {
    saved = JSON.parse(localStorage.getItem(THEME_KEY) ?? "null");
  } catch {
    // Blocked storage or a damaged value: fall back to the default.
  }
  return {
    mode: known(MODES, saved?.mode) ? saved.mode : DEFAULT_THEME.mode,
    palette: known(PALETTES, saved?.palette)
      ? saved.palette
      : DEFAULT_THEME.palette,
  };
}

/**
 * Remember the theme on this device. Storage failures are ignored: the
 * choice still applies for this page, it just isn't remembered.
 * @param {Theme} theme
 */
export function saveTheme(theme) {
  try {
    localStorage.setItem(
      THEME_KEY,
      JSON.stringify({ mode: theme.mode, palette: theme.palette }),
    );
  } catch {
    // Private mode or a full quota: nothing more to do.
  }
}

/**
 * Each palette's page colour (its `--fog` token in style.css) in light and
 * dark, for the browser's `theme-color` meta tags. `public/theme-init.js`
 * keeps a copy for first paint; theme.test.js checks the two agree.
 */
export const THEME_COLORS = {
  green: { light: "#e9f0ec", dark: "#111c18" },
  blue: { light: "#e9eff5", dark: "#0f1720" },
  purple: { light: "#efecf4", dark: "#16121d" },
  pink: { light: "#f6eef2", dark: "#1c1318" },
};

/**
 * Point the `theme-color` meta tags at the theme's page colour. In "system"
 * each tag keeps its own side (its `media` query decides which applies); a
 * pinned mode sets both tags to that mode's colour, so the browser chrome
 * ignores the operating system's setting just as the page does.
 * @param {Theme} theme
 * @param {Document} [doc]
 */
export function applyThemeColor(theme, doc = document) {
  const colors = THEME_COLORS[theme.palette] ?? THEME_COLORS.green;
  for (const meta of doc.querySelectorAll('meta[name="theme-color"]')) {
    const side = (meta.getAttribute("media") ?? "").includes("dark")
      ? "dark"
      : "light";
    meta.setAttribute(
      "content",
      colors[theme.mode === "system" ? side : theme.mode],
    );
  }
}

/**
 * Apply the theme to the page.
 * @param {Theme} theme
 * @param {HTMLElement} [root] Element carrying the attributes (`<html>`).
 */
export function applyTheme(theme, root = document.documentElement) {
  root.dataset.theme = theme.mode;
  root.dataset.palette = theme.palette;
  applyThemeColor(theme, root.ownerDocument);
}
