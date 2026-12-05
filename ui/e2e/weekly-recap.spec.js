/**
 * The gentle weekly recap, end to end, in the "missed" demo workspace.
 *
 * The server's own recap endpoint is read first; the page must then show the
 * same calm sentence behind the small "This week" link, with no shaming words,
 * and the card must dismiss and come back from the link. The workspace is
 * shared with other specs, so nothing here depends on exact minutes.
 */
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

test("weekly recap: open from the link, calm wording, dismiss", async ({
  page,
}) => {
  // The demo cookie is set by the first page load, so read the API after it.
  await page.goto("/?demo=missed");
  const zone = await page.evaluate(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone,
  );
  const recap = await (
    await page.request.get(
      `/api/scheduling/recap?tz=${encodeURIComponent(zone)}`,
    )
  ).json();
  expect(recap.week_start).toBe("2026-12-07");

  await page.getByRole("button", { name: /^Your plan/ }).click();
  // A first visit may greet the student with last week's card; put it away.
  const greeting = page.getByRole("region", { name: "Your last week" });
  if (await greeting.isVisible()) {
    await greeting.getByRole("button", { name: "Dismiss" }).click();
  }

  await page.getByRole("button", { name: "This week" }).click();
  const card = page.getByRole("region", { name: "Your week" });
  await expect(card).toBeVisible();
  await expect(card.getByText(recap.message)).toBeVisible();
  await expect(card).not.toContainText(/missed|behind|failed|!/i);

  await card.getByRole("button", { name: "Dismiss" }).click();
  await expect(card).toHaveCount(0);
  await expect(page.getByRole("button", { name: "This week" })).toBeFocused();
});
