import { expect, test, type APIRequestContext } from "@playwright/test";

/** Open a run and start a claim in it, as the agent does. */
async function start(
  request: APIRequestContext,
  claimId: string,
  runId: string,
) {
  await request.post("/api/runs", { data: { run_id: runId, cap: 1 } });
  await request.post(`/api/claims/${claimId}/start`, {
    data: { thread_id: `${runId}-thread`, run_id: runId },
  });
}

const decision = (payout: number) => ({
  decision: "approve",
  payout,
  section: "7. Emergency Medical",
  reason: "The treatment was necessary and covered.",
});

test("the claim page follows the agent at work", async ({ page, request }) => {
  await page.goto("/claims/CLM-1003");
  await expect(page.getByText("No decision yet.")).toBeVisible();

  const api = "/api/claims/CLM-1003";
  await start(request, "CLM-1003", "e2e-1");
  await request.post(`${api}/steps`, {
    data: {
      kind: "tool_call",
      content: JSON.stringify({
        name: "get_claim",
        args: { claim_id: "CLM-1003" },
      }),
    },
  });
  await expect(page.locator("h1").getByText("In progress")).toBeVisible();
  await expect(page.getByText("Calls get_claim")).toBeVisible();

  await request.post(`${api}/steps`, {
    data: { kind: "message", content: "Approved for $900.00." },
  });
  await expect(page.getByText("Approved for $900.00.")).toBeVisible();

  await request.post(`${api}/decision`, { data: decision(900) });
  await request.post(`${api}/payment`, { data: { amount: 900 } });
  await expect(page.locator("h1").getByText("Decided")).toBeVisible();
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.getByText("Paid $900.00")).toBeVisible();
});

test("a handler signs off a held payout", async ({ page, request }) => {
  const api = "/api/claims/CLM-1020";
  await start(request, "CLM-1020", "e2e-2");
  await request.post(`${api}/decision`, { data: decision(1350) });
  const payment = await request.post(`${api}/payment`, {
    data: { amount: 1350 },
  });
  expect(payment.status()).toBe(403);

  await page.goto("/claims/CLM-1020");
  await expect(
    page.locator("h1").getByText("Waiting for sign-off"),
  ).toBeVisible();
  await page.getByLabel("Handler").selectOption({ label: "Dana Whitfield" });
  await page.getByRole("button", { name: "Sign off" }).click();
  await expect(page.locator("h1").getByText("Decided")).toBeVisible();
  await expect(
    page.getByText("Paid $1,350.00, signed off by Dana Whitfield"),
  ).toBeVisible();
});
