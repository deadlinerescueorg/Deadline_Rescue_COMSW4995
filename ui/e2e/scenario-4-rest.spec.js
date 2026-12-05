/**
 * Scenario 4 of docs/demo.md: rest the planner protects.
 *
 * In the workspace with an approved plan, set rest rules in Settings → Rest
 * (Sunday off, lunch kept free, no study before 2 PM) and replan: work moves
 * out of rest time and the plan names the rule that moved it. Then take five
 * more days off, so the work no longer fits: the message says rest is why,
 * points to the Rest settings, and one tap makes this one plan with some rest
 * time. The rules are cleared again afterwards, so the shared demo workspace
 * is left as the seed made it.
 */
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";

const CSRF = { "X-Requested-With": "deadline-rescue" };
const REST = "/api/scheduling/constraints/rest";
const SAVED = "Rest saved. Your next plan keeps this time free.";

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

test.afterEach(async ({ page }) => {
  // Leave the shared workspace without rest rules for any later run.
  const reset = await page.request.put(REST, { headers: CSRF, data: {} });
  expect(reset.ok()).toBeTruthy();
});

/** Open Settings and bring the Rest section into view. */
async function openRest(page) {
  await page.getByRole("button", { name: "Settings" }).click();
  const heading = page.getByRole("heading", { name: "Rest" });
  await heading.scrollIntoViewIfNeeded();
  await expect(heading).toBeVisible();
}

/** Save the Rest section and close Settings. */
async function saveRest(page) {
  await page.getByRole("button", { name: "Save rest" }).click();
  await expect(page.getByText(SAVED)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Settings" })).toBeHidden();
}

test("scenario 4: rest rules shape the plan and never bend silently", async ({
  page,
}) => {
  await page.goto("/?demo=missed");
  await expect(page.getByText("Problem Set 3").first()).toBeVisible();

  // 1. Settings → Rest: Sunday off, lunch kept free, nothing before 2 PM.
  await openRest(page);
  await page.getByRole("checkbox", { name: "Sunday" }).check();
  await page.getByRole("button", { name: "Add a meal time" }).click();
  await expect(page.getByLabel("Meal 1 starts at")).toHaveValue("12:00");
  await page.getByRole("checkbox", { name: "No study before" }).check();
  await page.getByLabel("Earliest study time").fill("14:00");
  await expect(
    page.getByText(
      "Sundays off, meals at 12 PM–1 PM, and nothing before 2 PM.",
    ),
  ).toBeVisible();
  await saveRest(page);

  // 2. Replan: work leaves rest time, and the plan says which rule moved it.
  await page
    .getByRole("button", { name: "Replan, keeping what I can" })
    .first()
    .click();
  await expect(
    page.getByText("Draft ready. Look it over, then approve it."),
  ).toBeVisible();
  await page.getByText("About this plan").click();
  await expect(
    page.getByText(
      "Your rest is protected: Sundays off, 12:00-1:00 PM kept free for " +
        "meals, and no study before 2:00 PM.",
    ),
  ).toBeVisible();
  await expect(
    page.getByText(/you don't study before 2:00 PM, so this moved/).first(),
  ).toBeVisible();

  // 3. Five more days off leave too little time: say so, calmly.
  await openRest(page);
  for (const day of ["Tuesday", "Wednesday", "Thursday", "Friday"]) {
    await page.getByRole("checkbox", { name: day }).check();
  }
  await page.getByRole("checkbox", { name: "Saturday" }).check();
  // Monday stays open: every week keeps a study day.
  await expect(page.getByRole("checkbox", { name: "Monday" })).toBeDisabled();
  await saveRest(page);
  await page
    .getByRole("button", {
      name: /^(Replan, keeping what I can|Make a new draft)$/,
    })
    .first()
    .click();
  await expect(
    page.getByText("The work doesn’t fit in these two weeks as things stand."),
  ).toBeVisible();
  await expect(page.getByText(/rest/).first()).toBeVisible();

  // The pointer opens Settings right at Rest.
  await page.getByRole("button", { name: "Change my rest rules" }).click();
  await expect(page.getByRole("heading", { name: "Rest" })).toBeFocused();
  await page.keyboard.press("Escape");

  // One tap: this plan alone may use rest time where nothing else is left.
  await page
    .getByRole("button", { name: "Use some rest time, just this once" })
    .first()
    .click();
  await expect(
    page.getByText(/This plan uses some of your rest time, just this once/),
  ).toBeVisible();
  await page.getByText("About this plan").click();
  await expect(
    page.getByText(/Just this once, this plan uses .+ of your rest time/),
  ).toBeVisible();
});
