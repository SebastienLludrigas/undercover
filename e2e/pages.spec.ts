import { expect, test } from "@playwright/test";

test("the queue lists the claims and opens one", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Claims queue" }),
  ).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(25);
  await page.getByRole("link", { name: "CLM-1001" }).click();
  await expect(page).toHaveURL("/claims/CLM-1001");
  await expect(page.getByText(/My flight home from Rome/)).toBeVisible();
});

test("the header opens the instructions", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Instructions" }).click();
  await expect(page).toHaveURL("/instructions");
  await expect(
    page.getByRole("heading", { name: "Running the queue" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
  await expect(
    page.getByText(/`read_section` the text of one section/),
  ).toBeVisible();
});

test("the header switches between light and dark mode", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  const background = () =>
    page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(await background()).toBe("rgb(240, 244, 245)");
  await page.getByRole("button", { name: "Dark mode" }).click();
  expect(await background()).toBe("rgb(4, 35, 46)");
  await page.reload();
  await expect(page.getByRole("button", { name: "Light mode" })).toBeVisible();
  expect(await background()).toBe("rgb(4, 35, 46)");
});
