/**
 * Apply the saved appearance before the page first paints.
 *
 * Loaded as a plain, render-blocking script from <head> in index.html, so the
 * page never flashes the wrong mode or palette. It is a same-origin file, not
 * inline code, so a strict Content-Security-Policy (`script-src 'self'`)
 * allows it. Keep the ids in step with MODES and PALETTES in src/theme.js;
 * src/theme.test.js runs this file to check they match.
 */
(() => {
  const modes = ["system", "light", "dark"];
  const palettes = ["green", "blue", "purple", "pink"];
  let saved = null;
  try {
    saved = JSON.parse(localStorage.getItem("deadline-rescue:theme") ?? "null");
  } catch {
    // Blocked storage or a damaged value: use the default.
  }
  const root = document.documentElement;
  root.dataset.theme = modes.includes(saved?.mode) ? saved.mode : "system";
  root.dataset.palette = palettes.includes(saved?.palette)
    ? saved.palette
    : "green";
})();
