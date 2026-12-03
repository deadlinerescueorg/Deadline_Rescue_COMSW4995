/**
 * Scenario 2 of docs/demo.md: recovery after a missed work session.
 *
 * The seeded workspace holds a plan approved yesterday with 30 minutes of
 * Problem Set 3 logged. Log a little more, replan, read why sessions moved
 * and approve the new draft.
 */
import { expect, test } from "@playwright/test";

test("scenario 2: replan after a missed session", async ({ page }) => {
  await page.goto("/?demo=missed");
  await expect(
    page.getByRole("heading", { name: "Your plan needs a quick refresh." }),
  ).toBeVisible();

  // 1. Problem Set 3 shows its progress; log a little more (optional step).
  await expect(page.getByText("Problem Set 3").first()).toBeVisible();
  await page.getByRole("button", { name: "Log time" }).first().click();
  await page.getByLabel("Minutes").fill("15");
  await page.getByRole("button", { name: "Log completed work" }).click();
  await expect(page.getByText("Progress saved.")).toBeVisible();

  // 3. Replan.
  await page
    .getByRole("button", { name: "Replan, keeping what I can" })
    .click();

  // 4. A draft appears; the changes are explained.
  await expect(
    page.getByText("Draft ready. Look it over, then approve it."),
  ).toBeVisible();
  await page.getByText("Why sessions moved").click();
  // The missed work comes back as "added" lines at any hour. Whether one
  // session also "moved from ... because other changes needed that time"
  // depends on the time of day (docs/demo.md, "If something looks off").
  await expect(
    page.getByText(/: added \w{3} \w{3} \d+ /).first(),
  ).toBeVisible();

  // 5. Approve.
  await page.getByRole("button", { name: "Approve this plan" }).click();
  await expect(page.getByText(/Plan approved/)).toBeVisible();
});
