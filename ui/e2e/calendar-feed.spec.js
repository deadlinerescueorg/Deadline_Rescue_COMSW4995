/**
 * Settings → Calendar against the real server: subscribe, fetch the public
 * feed the way a calendar app would (no cookie), then turn it off.
 *
 * Uses the seeded "missed" workspace, which already has an approved plan.
 */
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

test("a student subscribes, the public feed serves the plan, and Turn off ends it", async ({
  page,
  playwright,
  baseURL,
}) => {
  await page.goto("/?demo=missed");
  await page.getByRole("button", { name: "Settings" }).click();
  const settings = page.getByRole("dialog", { name: "Settings" });
  await expect(
    settings.getByText(/Anyone with this link can see your study-session/),
  ).toBeVisible();
  await settings
    .getByRole("button", { name: "Subscribe in your calendar app" })
    .click();
  const link = await settings.getByLabel("Your calendar link").inputValue();
  expect(link).toMatch(/\/api\/scheduling\/feed\/[\w-]{43}\.ics$/);

  // A calendar app sends no cookie, so use a fresh request context.
  const anonymous = await playwright.request.newContext({ baseURL });
  const feed = await anonymous.get(link);
  expect(feed.status()).toBe(200);
  expect(feed.headers()["content-type"]).toContain("text/calendar");
  const body = await feed.text();
  expect(body).toContain("BEGIN:VEVENT");
  expect(body).toContain("REFRESH-INTERVAL");

  await settings.getByRole("button", { name: "Turn off" }).click();
  await expect(
    settings
      .getByRole("region", { name: "Calendar", exact: true })
      .getByRole("status"),
  ).toContainText("turned off");
  expect((await anonymous.get(link)).status()).toBe(404);
  await anonymous.dispose();
});
