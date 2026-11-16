import { expect, test as setup } from "@playwright/test";

const DANA = "dana.whitfield@undercover.example";
const PASSWORD = "stand-in-password";
const SIGNED_IN = "e2e/.auth/dana.json";

setup("sign in as Dana Whitfield", async ({ page }) => {
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(DANA);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("banner")).toContainText("Dana Whitfield");
  await page.context().storageState({ path: SIGNED_IN });
});
