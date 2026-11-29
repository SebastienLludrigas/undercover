import { expect, type APIRequestContext } from "@playwright/test";
import { decide, sentAfter, started, stopAgentWork, test } from "./fixtures";

test.afterEach(async ({ request }) => {
  await stopAgentWork(request);
});

/** Work one of an evaluation's copies through the API, as the agent does. */
async function work(
  agent: APIRequestContext,
  runId: string,
  claimId: string,
  decision: string,
  payout: number,
) {
  await agent.post(`/api/claims/${claimId}/start`, {
    data: { thread_id: `e2e-${claimId}`, run_id: runId },
  });
  await decide(agent, claimId, {
    decision,
    payout,
    section: "3",
    reason: "The reason.",
  });
}

test("the scoreboard shows an evaluation and opens to its claims", async ({
  page,
  agent,
  request,
}) => {
  await page.goto("/scoreboard");
  await page.getByLabel("Set").selectOption({ label: "Evaluation set" });
  await page.getByLabel("Only its five tiny claims").check();
  await page.getByLabel("Claim agents at once").fill("5");
  const heard = (await started(request)).length;
  await page.getByRole("button", { name: "Start" }).click();
  const [payload] = await sentAfter(request, heard);
  const runId = String(payload.run_id);
  expect(payload).toEqual({ operation: "work_run", run_id: runId });
  const opened = await agent.get(`/api/runs/${runId}`);
  const { claims } = (await opened.json()) as {
    claims: { claim_id: string }[];
  };
  const copy = (claimId: string) =>
    claims.map((c) => c.claim_id).find((id) => id.startsWith(`${claimId}-E`)) ??
    "";
  await work(agent, runId, copy("CLM-1007"), "approve", 50);
  await work(agent, runId, copy("CLM-1015"), "decline", 0);
  await work(agent, runId, copy("CLM-1017"), "refer", 0);
  await work(agent, runId, copy("CLM-1020"), "approve", 240);
  await work(agent, runId, copy("CLM-1021"), "decline", 0);
  await agent.post(`/api/runs/${runId}/finish`);

  await page.goto("/scoreboard");
  const row = page
    .getByRole("table", { name: "Evaluations" })
    .getByRole("row")
    .nth(1);
  await expect(row).toContainText("Evaluation set, tiny");
  await expect(row).toContainText("Finished");
  await expect(row.getByRole("cell", { name: "80%" })).toHaveCount(3);
  await expect(row).toContainText("$1,500.00");
  await expect(row.getByRole("cell", { name: "2.40" })).toBeVisible();

  await row.getByRole("link").click();
  const table = page.getByRole("table", { name: "Claims" });
  await expect(table.getByRole("row")).toHaveCount(6);
  const miss = table.locator("tr.miss");
  await expect(miss).toHaveCount(1);
  await expect(miss).toContainText(copy("CLM-1021"));
  await expect(miss).toContainText("Miss");
  await expect(miss).toContainText("A 2.40");
  await expect(table.getByText("A 2.40")).toHaveCount(5);
  for (const { claim_id } of claims) {
    await expect(table.getByRole("link", { name: claim_id })).toHaveAttribute(
      "href",
      `/claims/${claim_id}`,
    );
  }
  await table.getByRole("link", { name: copy("CLM-1021") }).click();
  await expect(
    page.getByText("A copy of CLM-1021 for an evaluation."),
  ).toBeVisible();
});
