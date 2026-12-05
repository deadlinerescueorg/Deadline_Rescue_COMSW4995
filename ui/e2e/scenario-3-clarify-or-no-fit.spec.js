/**
 * Scenario 3 of docs/demo.md: a case that needs clarification or cannot fit.
 *
 * Part A: an ambiguous deadline is flagged instead of guessed.
 * Part B: a 13 hour exam does not fit. One click on a suggested fix saves a
 * higher daily limit and remakes the plan; or "Make the best plan anyway"
 * plans what fits and names what gets less time. Either way the student can
 * draft an email asking the instructor for more time (no key: the server's
 * template), review it, and nothing is sent.
 */
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { freezeBrowserClock } from "./clock.js";
import { seedFile } from "./inputs.js";

test.beforeEach(async ({ page }) => {
  await freezeBrowserClock(page);
});

/** Part B up to the infeasible result, shared by both ways out. */
async function overloadThatDoesNotFit(page) {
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
      /needs \d+ hours?( \d+ minutes?)?, but only \d+ hours?( \d+ minutes?)? of study time remain before then/,
    ),
  ).toBeVisible();
}

/**
 * Open the email dialog from `opener` (a locator for the button), check that
 * the draft names `title` (a pattern source), and close it with Escape.
 */
async function askForMoreTime(page, opener, title) {
  await opener.click();
  const dialog = page.getByRole("dialog", { name: "Ask for more time" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel("Email")).toHaveValue(
    new RegExp(
      `Dear \\[Instructor name\\],[\\s\\S]*${title}[\\s\\S]*\\[Your name\\]`,
    ),
  );
  await expect(dialog.getByLabel("Subject")).toHaveValue(
    new RegExp(`^Request for an extension: ${title}`),
  );
  await expect(
    dialog.getByText("You review and send it yourself."),
  ).toBeVisible();
  await expect(
    dialog.getByRole("link", { name: "Open in email app" }),
  ).toHaveAttribute("href", /^mailto:\?subject=/);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
}

const ASK = "Draft an email asking for more time";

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
  await overloadThatDoesNotFit(page);

  // One click raises the daily limit; the plan is remade automatically.
  await expect(page.getByText("Your limit is 4 h a day now.")).toBeVisible();
  await expect(
    page.getByRole("button", { name: /Study from 7 AM to 11 PM/ }),
  ).toBeVisible();
  await page.getByRole("button", { name: /Allow up to 6 h a day/ }).click();
  await expect(page.getByText(/Here’s your plan/)).toBeVisible();
});

test("scenario 3: make the best plan anyway when it cannot all fit", async ({
  page,
}) => {
  await page.goto("/?demo=loaded");
  await expect(page.getByText("Your assignments")).toBeVisible();
  // The demo seeds this shared workspace once; the first test may have
  // raised its daily limit, so put the seeded limits (scripts/demo.py) back.
  const reset = await page.request.put("/api/scheduling/constraints", {
    headers: { "X-Requested-With": "deadline-rescue" },
    data: {
      daily_max_minutes: 240,
      blocked: [],
      study_start: "09:00",
      study_end: "21:00",
    },
  });
  expect(reset.ok()).toBeTruthy();
  // Other specs share this workspace and the first test above saved its own
  // Take-Home Exam, so remove the assignments they added: the picker must be
  // checked from exactly the workspace the presenter starts with.
  const workspace = await page.request.get("/api/intake/workspace");
  expect(workspace.ok()).toBeTruthy();
  for (const task of (await workspace.json()).tasks) {
    if (task.title !== "Take-Home Exam" && task.title !== "Peer Review")
      continue;
    const removed = await page.request.delete(`/api/intake/tasks/${task.id}`, {
      headers: { "X-Requested-With": "deadline-rescue" },
    });
    expect(removed.ok()).toBeTruthy();
  }
  await page.reload();
  await expect(page.getByText("Your assignments")).toBeVisible();
  await overloadThatDoesNotFit(page);

  // Ask for more time: with no key, the server fills its own template.
  // The picker already starts on the assignment the plan can't fit.
  await expect(
    page.getByLabel("Which assignment?").locator("option:checked"),
  ).toHaveText("Take-Home Exam");
  await askForMoreTime(
    page,
    page.getByRole("button", { name: ASK }),
    "Take-Home Exam",
  );

  // In Spanish mode the same email is written in Spanish.
  const saved = await page.request.get("/api/intake/workspace");
  const exam = (await saved.json()).tasks.find(
    (task) => task.title === "Take-Home Exam",
  );
  const asked = await page.request.post("/api/agent/extension-draft", {
    headers: {
      "X-Requested-With": "deadline-rescue",
      "X-Chat-Language": "es",
    },
    data: {
      task_id: exam.id,
      start_date: "2026-12-07",
      timezone: "America/New_York",
    },
  });
  expect(asked.ok()).toBeTruthy();
  const spanish = await asked.json();
  expect(spanish.language).toBe("es");
  expect(spanish.subject).toMatch(/^Solicitud de prórroga: Take-Home Exam/);
  expect(spanish.body).toContain("Estimado/a [Nombre del profesor]:");
  expect(spanish.body).not.toContain("Dear");

  // Plan what fits, most important first, and say what gets less time.
  await page.getByRole("button", { name: "Make the best plan anyway" }).click();
  await expect(
    page.getByRole("heading", { name: "Here’s the best plan that fits." }),
  ).toBeVisible();
  await expect(
    page.getByText(/Take-Home Exam gets .* of its 13 h/).first(),
  ).toBeVisible();
  await expect(
    page.getByText(/^Gets .* of .* in this plan$|^Not in this plan$/).first(),
  ).toBeVisible();
  await expect(page.getByText(/Every deadline/)).toHaveCount(0);

  // A cut-short assignment offers the same email. Which one the solver cuts
  // depends on the shared workspace, so only check that it names its title.
  await askForMoreTime(
    page,
    page.locator("ul.assignments").getByRole("button", { name: ASK }).first(),
    "\\S+",
  );

  // It is a normal draft: approving it never claims everything is covered.
  await page.getByRole("button", { name: "Approve this plan" }).click();
  await expect(page.getByText(/Plan approved: /)).toBeVisible();
  await expect(page.getByText(/Every deadline/)).toHaveCount(0);
});
