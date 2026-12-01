import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { COPILOT, decide, stopAgentWork, test } from "./fixtures";

test.afterEach(async ({ request }) => {
  await stopAgentWork(request);
});

interface CopilotPayload {
  operation: string;
  sign_in: string;
  checked_as: string | null;
}

function sidebar(page: Page) {
  return page.getByRole("complementary", { name: "Copilot" });
}

async function ask(page: Page, message: string) {
  const box = sidebar(page).getByLabel("Ask the Copilot");
  await box.fill(message);
  await box.press("Enter");
}

/** Hold a claim for a sign-off over the limit, as the agent does. */
async function hold(agent: APIRequestContext, claimId: string) {
  await agent.post(`/api/claims/${claimId}/start`, {
    data: { thread_id: `e2e-copilot-${claimId}`, run_id: null },
  });
  await decide(agent, claimId, {
    decision: "approve",
    payout: 1350,
    section: "7. Emergency Medical",
    reason: "The treatment was necessary and covered.",
  });
}

test("the Copilot looks up, acts, is refused and answers", async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  await ask(page, "What's going on?");
  const cards = sidebar(page).locator(".copilot-card");
  await expect(cards).toHaveCount(1);
  await expect(cards.nth(0)).toContainText("get_claim");
  await expect(cards).toHaveCount(2);
  await expect(cards.nth(1)).toContainText("start_dispatch");
  await expect(
    page.getByRole("region", { name: "Latest dispatch" }),
  ).toContainText("Running");
  await expect(cards).toHaveCount(3);
  await expect(cards.nth(2)).toContainText("Refused: Claim CLM-9999 not found");
  const answer = sidebar(page).locator(".copilot-answer");
  await expect(answer.getByRole("table")).toBeVisible();
  await expect(answer.getByRole("listitem")).toHaveCount(2);
  const overflows = await sidebar(page)
    .locator(".copilot-conversation")
    .evaluate((element) => element.scrollWidth > element.clientWidth);
  expect(overflows).toBe(false);

  await answer.getByRole("link", { name: "CLM-1011" }).first().click();
  await expect(page).toHaveURL(/\/claims\/CLM-1011$/);
  await expect(sidebar(page).locator(".copilot-answer")).toBeVisible();

  const payloads = (await (
    await request.get(`${COPILOT}/started`)
  ).json()) as CopilotPayload[];
  const last = payloads.at(-1);
  expect(last?.sign_in).toBeTruthy();
  expect(last?.checked_as).toBe("Dana Whitfield");
});

test("a sign-off waits on its card, survives a reload and pays", async ({
  page,
  agent,
}) => {
  await hold(agent, "CLM-1012");
  await page.goto("/");
  await ask(page, "Sign off CLM-1012");
  const card = sidebar(page).getByRole("region", {
    name: "Confirm the sign-off",
  });
  await expect(card).toContainText("$1,350.00");
  await expect(card).toContainText("The treatment was necessary and covered.");
  await expect(sidebar(page).getByLabel("Ask the Copilot")).toHaveAttribute(
    "placeholder",
    "Answer the confirmation above first",
  );

  await page.reload();
  await sidebar(page).getByText("Earlier conversations").click();
  await sidebar(page)
    .getByRole("button", { name: "Sign off CLM-1012" })
    .click();
  await card.getByRole("button", { name: "Sign off and pay" }).click();
  await expect(card).toContainText("Signed off and paid");

  await page.goto("/claims/CLM-1012");
  await expect(
    page.getByText(/^Paid \$1,350\.00, signed off by Dana Whitfield on .+/),
  ).toBeVisible();
});

test("a canceled sign-off leaves the claim waiting", async ({
  page,
  agent,
}) => {
  await hold(agent, "CLM-1013");
  await page.goto("/");
  await ask(page, "Sign off CLM-1013");
  const card = sidebar(page).getByRole("region", {
    name: "Confirm the sign-off",
  });
  await card.getByRole("button", { name: "Cancel" }).click();
  await expect(card).toContainText("Canceled");
  await expect(sidebar(page).locator(".copilot-answer")).toContainText(
    "I haven't signed off CLM-1013",
  );
  await page.goto("/claims/CLM-1013");
  await expect(
    page.locator("h1").getByText("Waiting for sign-off"),
  ).toBeVisible();
});

test("the sidebar sits beside the page when wide and over it when narrow", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/");
  const main = await page.locator("main").boundingBox();
  const aside = await sidebar(page).boundingBox();
  expect((main?.x ?? 0) + (main?.width ?? 0)).toBeLessThanOrEqual(
    aside?.x ?? 0,
  );

  await page.setViewportSize({ width: 800, height: 800 });
  const narrowMain = await page.locator("main").boundingBox();
  const narrowAside = await sidebar(page).boundingBox();
  expect((narrowMain?.x ?? 0) + (narrowMain?.width ?? 0)).toBeGreaterThan(
    narrowAside?.x ?? 0,
  );
  const scrolls = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(scrolls).toBe(false);
});
