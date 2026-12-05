// @vitest-environment node
/** Checks the web app manifest and index.html meet installability basics. */
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const root = join(import.meta.dirname, "..");
const manifest = JSON.parse(
  readFileSync(join(root, "public", "manifest.webmanifest"), "utf8"),
);
const html = readFileSync(join(root, "index.html"), "utf8");

describe("web app manifest", () => {
  it("has the fields installability needs", () => {
    expect(manifest.name).toBe("Deadline Rescue");
    expect(manifest.short_name).toBeTruthy();
    expect(manifest.start_url).toBe("/");
    expect(manifest.scope).toBe("/");
    expect(manifest.display).toBe("standalone");
  });

  it("uses the default Green palette's page colour", () => {
    // The light "--fog" of the green palette in style.css, also the light
    // theme-color in index.html.
    expect(manifest.theme_color).toBe("#e9f0ec");
    expect(manifest.background_color).toBe("#e9f0ec");
    expect(html).toContain('content="#e9f0ec"');
  });

  it("lists 192, 512 and maskable icons that exist", () => {
    const find = (sizes, purpose) =>
      manifest.icons.find((i) => i.sizes === sizes && i.purpose === purpose);
    expect(find("192x192", "any")).toBeTruthy();
    expect(find("512x512", "any")).toBeTruthy();
    expect(find("512x512", "maskable")).toBeTruthy();
    for (const icon of manifest.icons) {
      expect(icon.type).toBe("image/png");
      expect(existsSync(join(root, "public", icon.src))).toBe(true);
    }
  });

  it("is linked from index.html along with the touch icon", () => {
    expect(html).toContain('rel="manifest" href="/manifest.webmanifest"');
    expect(html).toContain('rel="apple-touch-icon"');
    expect(
      existsSync(join(root, "public", "icons", "apple-touch-icon.png")),
    ).toBe(true);
  });
});

describe("Spanish web app manifest", () => {
  const spanish = JSON.parse(
    readFileSync(join(root, "public", "manifest.es.webmanifest"), "utf8"),
  );

  it("differs from the English one only in its language and description", () => {
    expect(spanish.lang).toBe("es");
    expect(spanish.description).toBeTruthy();
    expect(spanish.description).not.toBe(manifest.description);
    const withoutText = (value) => ({
      ...value,
      description: undefined,
      lang: undefined,
    });
    expect(withoutText(spanish)).toEqual(withoutText(manifest));
  });
});
