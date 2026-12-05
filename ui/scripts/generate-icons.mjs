/**
 * Generate the app icons (`public/icons/`) from one calm design: a soft
 * daybreak sun with a check mark, rising over a green hill.
 *
 * Run with `npm run icons` after changing the artwork. The icon images are committed,
 * so a normal build and the tests never need this script. It rasterizes the
 * SVG with Playwright's Chromium (already a dev dependency), so no image
 * library is added. Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to use another
 * Chromium binary.
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const OUT = join(
  dirname(fileURLToPath(import.meta.url)),
  "..",
  "public",
  "icons",
);

// Brand colours from the default Green palette (src/style.css).
const PINE = "#1f4d40";
const HILL = "#2f6a58";
const DAYBREAK = "#f2c14e";
const MIST = "#fbfcfa";

/**
 * The artwork on a 512 by 512 canvas. Everything that matters sits inside the
 * central circle of radius 205, the maskable "safe zone", so a round or
 * squircle crop never clips it.
 *
 * @param {number} corner Corner radius of the background; 0 for full bleed.
 */
function artwork(corner) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <rect width="512" height="512" rx="${corner}" fill="${PINE}"/>
  <circle cx="256" cy="228" r="104" fill="${DAYBREAK}"/>
  <path d="M208 230 l35 36 l62 -72" fill="none" stroke="${PINE}"
    stroke-width="24" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M0 360 Q256 300 512 360 V512 H0 Z" fill="${HILL}"/>
  <path d="M0 420 Q256 372 512 420 V512 H0 Z" fill="${MIST}" opacity="0.18"/>
</svg>
`;
}

const ICONS = [
  { file: "icon-192.png", size: 192, corner: 112 },
  { file: "icon-512.png", size: 512, corner: 112 },
  { file: "icon-maskable-512.png", size: 512, corner: 0 },
  { file: "apple-touch-icon.png", size: 180, corner: 0 },
];

mkdirSync(OUT, { recursive: true });
writeFileSync(join(OUT, "icon.svg"), artwork(112));

const browser = await chromium.launch({
  executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined,
});
try {
  for (const { file, size, corner } of ICONS) {
    const page = await browser.newPage({
      viewport: { width: size, height: size },
    });
    await page.setContent(
      `<body style="margin:0;background:transparent">` +
        `<img width="${size}" height="${size}" src="data:image/svg+xml;utf8,${encodeURIComponent(artwork(corner))}">`,
    );
    await page.locator("img").screenshot({
      path: join(OUT, file),
      omitBackground: true,
    });
    await page.close();
  }
} finally {
  await browser.close();
}
