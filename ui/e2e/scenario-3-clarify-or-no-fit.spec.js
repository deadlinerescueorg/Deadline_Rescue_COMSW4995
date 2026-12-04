/**
 * Scenario 3 of docs/demo.md: a case that needs clarification or cannot fit.
 *
 * Part A: an ambiguous deadline is flagged instead of guessed.
 * Part B: a 13 hour exam does not fit, and one click on a suggested fix
 * saves a higher daily limit and remakes the plan.
 */
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";
import { seedFile } from "./inputs.js";

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

test("scenario 3: ask about an unclear date, then fix an overload", async ({
  page,
}) => {
  await page.goto("/?demo=loaded");
  await expect(page.getByText("Your assignments")).toBeVisible();

  // Part A, steps 1-2: the ambiguous deadline is flagged, not guessed.
  await page.getByRole("button", { name: "Add more" }).click();
  await page
    .getByLabel("Paste assignment instructions")
    .fill(readFileSync(seedFile("ambiguous-deadline.txt"), "utf8"));
  await page.getByRole("button", { name: "Find assignments" }).click();
  await expect(page.getByText("Peer Review").first()).toBeVisible();
  await expect(page.getByLabel("Due")).toHaveValue("");
  await expect(
    page.getByText("The text didn’t say clearly. When is it due?"),
  ).toBeVisible();
  await expect(page.getByText(/due next Friday/)).toBeVisible();

  // Step 3: discard it to keep part B clean.
  await page.getByRole("button", { name: /Discard/ }).click();

  // Part B: a workload that does not fit.
  await page.getByRole("button", { name: "Add more" }).click();
  await page
    .getByLabel("Paste assignment instructions")
    .fill(readFileSync(seedFile("overload.txt"), "utf8"));
  await page.getByRole("button", { name: "Find assignments" }).click();
  await page.getByRole("button", { name: "Save 1 assignment" }).click();
  await page.getByRole("button", { name: "Make my plan" }).first().click();
  await expect(
    page.getByRole("heading", {
      name: "This stretch is tight, but there are options.",
    }),
  ).toBeVisible();
  await expect(
    page.getByText("The work doesn’t fit in these two weeks as things stand."),
  ).toBeVisible();
  await expect(
    page.getByText(
      /needs \d+ minutes, but only \d+ minutes of study time remain before then/,
    ),
  ).toBeVisible();

  // One click raises the daily limit; the plan is remade automatically.
  await expect(page.getByText("Your limit is 4 h a day now.")).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Study from 7 AM to 11 PM/ }),
  ).toBeVisible();
  await page.getByRole("button", { name: /Allow up to 6 h a day/ }).click();
  await expect(page.getByText(/Here’s your plan/)).toBeVisible();
});
