/**
 * Settings → Appearance: a chosen mode and palette apply at once, survive a
 * reload (public/theme-init.js sets them before first paint) and override
 * the system colour scheme.
 */
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";

test.use({ colorScheme: "light" });

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

/** The page background (set on <html>), as the browser computed it. */
function background(page) {
  return page.evaluate(
    () => getComputedStyle(document.documentElement).backgroundColor,
  );
}

test("a chosen mode and palette apply at once and survive a reload", async ({
  page,
}) => {
  await page.goto("/?demo=fresh");
  const html = page.locator("html");
  await expect(html).toHaveAttribute("data-theme", "system");
  await expect(html).toHaveAttribute("data-palette", "green");
  const light = await background(page);

  await page.getByRole("button", { name: "Settings" }).click();
  const settings = page.getByRole("dialog", { name: "Settings" });
  const mode = settings.getByRole("group", { name: "Mode" });
  await mode.getByText("Dark", { exact: true }).click();
  await settings
    .getByRole("group", { name: "Colour" })
    .getByText("Pink", { exact: true })
    .click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await expect(html).toHaveAttribute("data-palette", "pink");
  const dark = await background(page);
  expect(dark).not.toBe(light);

  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await expect(html).toHaveAttribute("data-palette", "pink");
  expect(await background(page)).toBe(dark);

  // Back to the defaults, so later specs see the usual page.
  await page.getByRole("button", { name: "Settings" }).click();
  await mode.getByText("Match system", { exact: true }).click();
  await settings
    .getByRole("group", { name: "Colour" })
    .getByText("Green", { exact: true })
    .click();
  expect(await background(page)).toBe(light);
});
