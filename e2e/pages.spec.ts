import { expect, test } from "@playwright/test";

test("the queue lists the claims and opens one", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Claims queue" }),
  ).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(26);
  await page.getByRole("link", { name: "CLM-1001" }).click();
  await expect(page).toHaveURL("/claims/CLM-1001");
  await expect(page.getByText(/My flight home from Rome/)).toBeVisible();
});

test("the header opens the configuration, with version 1 current", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Instructions" })).toHaveCount(0);
  await page.getByRole("link", { name: "Configuration" }).click();
  await expect(page).toHaveURL("/configuration");
  const current = page.getByRole("region", { name: "Current version" });
  await expect(current.getByText("Version 1")).toBeVisible();
  await expect(current.getByText("Current", { exact: true })).toBeVisible();
  await expect(
    current.getByText(/`read_section` gives the text of one section/),
  ).toBeVisible();
});

test("a setting changes through the dialog and shows in the history", async ({
  page,
}) => {
  await page.goto("/settings");
  await page.getByLabel("Spending limit for each round").fill("0.75");
  await page.getByRole("button", { name: "Save changes" }).click();
  const dialog = page.getByRole("dialog");
  await expect(
    dialog.getByText("Spending limit for each round: $0.50 to $0.75"),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Save changes" }).click();
  await expect(dialog).toBeHidden();
  const changes = page.getByRole("table", { name: "Changes" });
  await expect(
    changes.getByRole("row", { name: /Spending limit for each round/ }),
  ).toContainText("$0.75");
  await expect(changes).toContainText("Dana Whitfield");
  await page.reload();
  await expect(page.getByLabel("Spending limit for each round")).toHaveValue(
    "0.75",
  );
});

test("the appearance switches to dark and back to the computer's", async ({
  page,
}) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/settings");
  const background = () =>
    page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(await background()).toBe("rgb(240, 244, 245)");
  await page.getByRole("radio", { name: "Dark" }).check();
  await expect.poll(background).toBe("rgb(4, 35, 46)");
  await page.reload();
  await expect(page.getByRole("radio", { name: "Dark" })).toBeChecked();
  expect(await background()).toBe("rgb(4, 35, 46)");
  await page.getByRole("radio", { name: "Same as the computer" }).check();
  await expect.poll(background).toBe("rgb(240, 244, 245)");
  await page.emulateMedia({ colorScheme: "dark" });
  await expect.poll(background).toBe("rgb(4, 35, 46)");
});

test.describe("signed out", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("a visit to the scoreboard lands on the sign-in page", async ({
    page,
  }) => {
    await page.goto("/scoreboard");
    await expect(page).toHaveURL("/sign-in");
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  });

  test("a wrong password says why", async ({ page }) => {
    await page.goto("/sign-in");
    await page.getByLabel("Email").fill("dana.whitfield@undercover.example");
    await page.getByLabel("Password").fill("wrong");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("alert")).toHaveText(
      "Invalid login credentials",
    );
  });
});

test("the header shows who is signed in, and signs out", async ({ page }) => {
  await page.goto("/");
  const header = page.getByRole("banner");
  await expect(header).toContainText("Dana Whitfield");
  await header.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL("/sign-in");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
});
