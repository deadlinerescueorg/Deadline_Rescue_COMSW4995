/**
 * Exam prep with spaced review, end to end, in the "loaded" demo workspace.
 *
 * Tick "Exam or quiz" on a saved assignment, see it saved, make the plan
 * again, and read in the plan's explanation that the review is spread over
 * several days (or squeezed into the few days that were free).
 *
 * The workspace is shared with other specs, so the task is always put back
 * to an ordinary assignment afterwards, even when a step fails.
 */
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";

const HEADERS = { "X-Requested-With": "deadline-rescue" };

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

test("exam prep: mark an exam, make the plan, review is spread out", async ({
  page,
}) => {
  await page.goto("/?demo=loaded");
  await expect(page.getByText("Your assignments")).toBeVisible();

  // 1. Mark the first assignment as an exam or quiz. The checkbox follows
  // the saved task, so it shows as ticked once the save is done.
  const box = page.getByRole("checkbox", { name: "Exam or quiz" }).first();
  const id = (await box.getAttribute("id"))
    .replace(/^task-/, "")
    .replace(/-kind$/, "");
  try {
    await box.click();
    await expect(
      page.getByText("Saved. Make the plan again to spread its review."),
    ).toBeVisible();
    await expect(box).toBeChecked();

    // 2. Make the plan again; the explanation mentions the spread-out review.
    await page.getByRole("button", { name: "Make my plan" }).first().click();
    await expect(page.getByText(/Here’s your plan/)).toBeVisible();
    // The explanation sits under "About this plan".
    await page.getByText("About this plan").first().click();
    await expect(
      page
        .getByText(/review is (spread|on)|review is split|free before/)
        .first(),
    ).toBeVisible();
  } finally {
    // 3. Put the demo workspace back for the other specs.
    const reset = await page.request.patch(
      `/api/intake/tasks/${encodeURIComponent(id)}`,
      { headers: HEADERS, data: { kind: "assignment" } },
    );
    expect(reset.ok()).toBeTruthy();
  }
});

test("the exam box and the priority picker never run together", async ({
  page,
}) => {
  await page.goto("/?demo=loaded");
  await expect(page.getByText("Your assignments")).toBeVisible();

  // Both options of the first assignment sit on one line; the gap between
  // them was once zero, so the labels read as a single word.
  const options = page.locator("label.priority-pick");
  const exam = await options.nth(0).boundingBox();
  const priority = await options.nth(1).boundingBox();
  expect(exam).not.toBeNull();
  expect(priority).not.toBeNull();
  const sameLine = Math.abs(exam.y - priority.y) < exam.height;
  if (sameLine) {
    expect(priority.x - (exam.x + exam.width)).toBeGreaterThanOrEqual(8);
  }
});
