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

export const THEME_KEY = "deadline-rescue:theme";

/** Light/dark modes, in the order Settings shows them. */
export const MODES = [
  { id: "system", label: "Match system" },
  { id: "light", label: "Light" },
  { id: "dark", label: "Dark" },
];

/** Colour palettes, in the order Settings shows them; Green is the default. */
export const PALETTES = [
  { id: "green", label: "Green" },
  { id: "blue", label: "Blue" },
  { id: "purple", label: "Purple" },
  { id: "pink", label: "Pink" },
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
 * Apply the theme to the page.
 * @param {Theme} theme
 * @param {HTMLElement} [root] Element carrying the attributes (`<html>`).
 */
export function applyTheme(theme, root = document.documentElement) {
  root.dataset.theme = theme.mode;
  root.dataset.palette = theme.palette;
}
