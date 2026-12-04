/**
 * Scenario 1 of docs/demo.md: a successful plan.
 *
 * Fresh workspace, add the busy calendar, extract the syllabus PDF, save the
 * four assignments, make a plan, approve it and download the calendar.
 */
import { expect, test } from "@playwright/test";
import { seedFile } from "./inputs.js";

test("scenario 1: from an empty workspace to an approved plan", async ({
  page,
}) => {
  await page.goto("/?demo=fresh");
  await expect(
    page.getByRole("heading", { name: "Let’s get you a plan." }),
  ).toBeVisible();

  // 1. Busy calendar first.
  await page
    .getByLabel("Calendar file (.ics)")
    .setInputFiles(seedFile("busy-calendar.ics"));
  await page.getByRole("button", { name: "Add calendar" }).click();
  await expect(
    page.getByText("Added busy-calendar.ics: 8 busy times."),
  ).toBeVisible();

  // 2. The syllabus PDF.
  await page
    .getByLabel("Syllabus or assignment PDF")
    .setInputFiles(seedFile("syllabus.pdf"));
  await page.getByRole("button", { name: "Find assignments" }).click();

  // 3. Four assignments to check, with ET deadlines converted.
  await expect(
    page.getByRole("heading", { name: "Check details" }),
  ).toBeVisible();
  await expect(page.getByLabel("Due")).toHaveCount(4);
  await expect(page.getByLabel("Time needed (hours)")).toHaveCount(4);
  await expect(
    page.getByText(
      "Converted from ET to America/New_York. Verify the deadline.",
    ),
  ).toHaveCount(4);
  await page.getByText("See where this came from").first().click();
  await page.getByRole("button", { name: "Save 4 assignments" }).click();

  // 4. Hero and the plan.
  await expect(
    page.getByRole("heading", {
      name: /You have 17 hours of work before \w{3}, \w{3} \d+\./,
    }),
  ).toBeVisible();
  // The hero and the plan panel both offer it; the hero's comes first.
  await page.getByRole("button", { name: "Make my plan" }).first().click();
  // Usually 5 days; late in the evening little of today is left, so the
  // same work spreads over one more day.
  await expect(
    // The day count depends on the time of day: late in the evening the
    // first sessions move to the next day, so it is 5 or 6.
    page.getByText(/Here’s your plan: 17 hours over [56] days\./),
  ).toBeVisible();

  // 5. Approve.
  await page.getByRole("button", { name: "Approve this plan" }).click();
  await expect(
    page.getByText(
      /Plan approved: 17 hours over [56] days\. Every deadline in these two weeks is covered\./,
    ),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "You’re on track." }),
  ).toBeVisible();

  // 6. Download the calendar.
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download calendar (.ics)" }).click();
  expect((await download).suggestedFilename()).toBe("deadline-rescue.ics");
});
