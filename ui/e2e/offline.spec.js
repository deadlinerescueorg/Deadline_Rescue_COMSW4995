/**
 * Offline "today": after one online visit the service worker has kept the
 * plan, so a reload with no network still shows it, says so calmly, and
 * leaves every write disabled.
 */
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

test("a cached plan opens offline and writes wait for a connection", async ({
  page,
  context,
}) => {
  const heading = page.getByRole("heading", {
    name: "Your plan needs a quick refresh.",
  });
  await page.goto("/?demo=missed");
  await expect(heading).toBeVisible();

  // The worker registers after load and claims the page; a reload now goes
  // through it, which stores the plan data.
  await page.evaluate(() => navigator.serviceWorker.ready);
  await page.waitForFunction(() => navigator.serviceWorker.controller);
  await page.reload();
  await expect(heading).toBeVisible();
  await page.waitForFunction(async () => {
    const cache = await caches.open("dr-data-v1");
    return (await cache.keys()).length >= 2;
  });

  await context.setOffline(true);
  await page.reload();

  await expect(heading).toBeVisible();
  await expect(page.getByRole("status").first()).toContainText(
    /^You're offline — here's your plan as of \d{1,2}:\d{2}\s?[AP]M\. Changes will need a connection\.$/,
  );

  // No write can be sent: every check-in button is locked.
  const prompt = page.getByRole("region", { name: "How did it go?" });
  const missed = prompt.getByRole("button", { name: /^Missed/ }).first();
  await expect(missed).toBeDisabled();
  await expect(prompt.getByRole("button", { disabled: false })).toHaveCount(0);

  // Back online: the page offers a refresh rather than silently going stale.
  await context.setOffline(false);
  await expect(page.getByRole("button", { name: "Refresh" })).toBeVisible();
});
