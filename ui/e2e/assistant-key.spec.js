/**
 * Bring-your-own-key: without a key the assistant asks for one, and the
 * prompt opens Settings at the Assistant section. No provider is contacted.
 */
import { expect, test } from "@playwright/test";

test("the assistant asks for a key and opens Settings → Assistant", async ({
  page,
}) => {
  await page.goto("/?demo=fresh");
  await page.getByRole("button", { name: "Add a key" }).click();
  const dialog = page.getByRole("dialog", { name: "Settings" });
  await expect(
    dialog.getByRole("heading", { name: "Assistant" }),
  ).toBeFocused();
  await expect(dialog.getByLabel("Key")).toHaveAttribute("type", "password");
});
