import { expect, test, type APIRequestContext } from "@playwright/test";
import { createServer, type Server } from "node:http";

/** A request the stand-in for the agent's service gets, such as
 * `POST /dispatches` with `{ n: 5 }`. */
interface AgentRequest {
  request: string;
  body: unknown;
}

const agentRequests: AgentRequest[] = [];
let agent: Server;

test.beforeAll(async () => {
  agent = createServer((request, response) => {
    let body = "";
    request.on("data", (chunk: Buffer) => {
      body += chunk.toString();
    });
    request.on("end", () => {
      agentRequests.push({
        request: `${request.method ?? ""} ${request.url ?? ""}`,
        body: body ? JSON.parse(body) : null,
      });
      response
        .writeHead(202, { "Content-Type": "application/json" })
        .end(JSON.stringify({ run_id: "stand-in" }));
    });
  });
  await new Promise<void>((resolve) => {
    agent.listen(8003, "127.0.0.1", resolve);
  });
});

test.afterAll(async () => {
  await new Promise((resolve) => {
    agent.close(resolve);
  });
});

/** Start a claim in no run, as the agent does when it works one claim. */
async function start(
  request: APIRequestContext,
  claimId: string,
  threadId: string,
) {
  await request.post(`/api/claims/${claimId}/start`, {
    data: { thread_id: threadId, run_id: null },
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
  await start(request, "CLM-1003", "e2e-1-thread");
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
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.locator("h1").getByText("In progress")).toBeVisible();
  await request.post(`${api}/payment`, { data: { amount: 900 } });
  await expect(page.locator("h1").getByText("Decided")).toBeVisible();
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.getByText("Paid $900.00")).toBeVisible();
});

test("a handler signs off a held payout", async ({ page, request }) => {
  const api = "/api/claims/CLM-1020";
  await start(request, "CLM-1020", "e2e-2-thread");
  await request.post(`${api}/decision`, { data: decision(1350) });
  const payment = await request.post(`${api}/payment`, {
    data: { amount: 1350 },
  });
  expect(payment.status()).toBe(403);

  await page.goto("/claims/CLM-1020");
  await expect(
    page.locator("h1").getByText("Waiting for sign-off"),
  ).toBeVisible();
  await expect(page.getByText("You sign off as Dana Whitfield.")).toBeVisible();
  await expect(page.getByRole("combobox")).toHaveCount(0);
  await page.getByRole("button", { name: "Sign off" }).click();
  await expect(page.locator("h1").getByText("In progress")).toBeVisible();
  await expect(page.getByText("Signed off by Dana Whitfield on")).toBeVisible();
  await expect
    .poll(() => agentRequests)
    .toContainEqual({ request: "POST /claims/CLM-1020/resume", body: null });

  await request.post(`${api}/payment`, { data: { amount: 1350 } });
  await expect(page.locator("h1").getByText("Decided")).toBeVisible();
  await expect(
    page.getByText(/^Paid \$1,350\.00, signed off by Dana Whitfield on .+/),
  ).toBeVisible();
});

test("the queue page follows a dispatch", async ({ page, request }) => {
  await page.goto("/");
  const panel = page.getByRole("region", { name: "Latest dispatch" });
  await expect(panel).toBeVisible();

  const runId = "e2e-dispatch";
  const claimIds = ["CLM-1006", "CLM-1007", "CLM-1008"];
  await request.post("/api/runs/dispatches", {
    data: {
      run_id: runId,
      n: 3,
      model: "openai/gpt-6-luna",
      reasoning_effort: "low",
    },
  });
  await request.put(`/api/runs/${runId}/claims`, {
    data: { claim_ids: claimIds },
  });
  const claims = panel.getByRole("list", { name: "Dispatched claims" });
  await expect(claims.getByRole("listitem")).toHaveCount(3);

  for (const claimId of claimIds) {
    await request.post(`/api/claims/${claimId}/start`, {
      data: { thread_id: `${runId}-${claimId}`, run_id: runId },
    });
    const line = claims.getByRole("listitem").filter({ hasText: claimId });
    await expect(line.getByText("In progress")).toBeVisible();
  }
  await request.post("/api/claims/CLM-1006/decision", {
    data: {
      decision: "refer",
      payout: 0,
      section: "4. Baggage",
      reason: "The airline's report is missing.",
    },
  });
  await request.post(`/api/runs/${runId}/finish`);
  await expect(
    panel.getByText("0 approved, 0 declined, and 1 referred."),
  ).toBeVisible();
  await expect(
    panel.getByText(
      "Not finished, for the next dispatch: CLM-1007 and CLM-1008.",
    ),
  ).toBeVisible();
});

test("a handler starts a dispatch", async ({ page }) => {
  await page.goto("/");
  const panel = page.getByRole("region", { name: "Latest dispatch" });
  await panel.getByLabel("Claim agents at once").fill("5");
  await panel.getByRole("button", { name: "Start" }).click();
  await expect
    .poll(() => agentRequests)
    .toContainEqual({ request: "POST /dispatches", body: { n: 5 } });
  await expect(panel.getByRole("button", { name: "Start" })).toBeEnabled();
  await expect(panel.getByRole("alert")).toHaveCount(0);
});

test("a handler starts an evaluation", async ({ page }) => {
  await page.goto("/scoreboard");
  await page.getByLabel("Set").selectOption({ label: "Held-out set" });
  await page.getByLabel("Only its five tiny claims").check();
  await page.getByLabel("Claim agents at once").fill("5");
  await page.getByRole("button", { name: "Start" }).click();
  await expect
    .poll(() => agentRequests)
    .toContainEqual({
      request: "POST /evaluations",
      body: { n: 5, eval_set: "held_out", tiny: true },
    });
});

test("a claim page shows what the agent read and its failures", async ({
  page,
  request,
}) => {
  const api = "/api/claims/CLM-1005";
  await start(request, "CLM-1005", "e2e-3-thread");
  for (const [document, number, title] of [
    ["policy_wording", 5, "Baggage and Personal Effects"],
    ["claims_manual", 7, "Interpretation notes"],
  ]) {
    const section = { document, number, title, text: "The text." };
    await request.post(`${api}/steps`, {
      data: {
        kind: "tool_result",
        content: JSON.stringify({
          name: "read_section",
          content: JSON.stringify(section),
        }),
      },
    });
  }
  await page.goto("/claims/CLM-1005");
  const read = page.locator("section", {
    has: page.getByRole("heading", { name: "What the agent read" }),
  });
  await expect(read.getByRole("listitem")).toHaveText([
    "Policy wording 5. Baggage and Personal Effects",
    "Claims manual 7. Interpretation notes",
  ]);

  const error = "the agent finished without a decision";
  await request.post(`${api}/failure`, { data: { error } });
  await request.post(`${api}/start`, {
    data: { thread_id: "e2e-3-again", run_id: null },
  });
  await request.post(`${api}/failure`, { data: { error } });
  await expect(page.getByText(`Failed: ${error}`)).toHaveCount(2);
  await expect(
    page.locator("h1").getByText("Left for a handler"),
  ).toBeVisible();
});

interface Version {
  instructions: string;
  model: string;
  reasoning_effort: string;
}

test("a handler approves the improver's change", async ({ page, request }) => {
  const current = (await (
    await request.get("/api/versions/current")
  ).json()) as Version;
  await request.post("/api/improver/rounds", {
    data: {
      round_id: "e2e-round",
      thread_id: "e2e-round-thread",
      started_by: "Dana Whitfield",
    },
  });
  await request.post("/api/improver/rounds/e2e-round/proposals", {
    data: {
      kind: "change",
      content: {
        instructions: `${current.instructions}\nCheck the dates first.`,
        model: current.model,
        reasoning_effort: current.reasoning_effort,
      },
      reason: "Most misses were claims filed too late.",
    },
  });

  await page.goto("/improvement");
  const proposal = page.getByRole("region", { name: "Proposed change" });
  await expect(
    proposal.locator("ins", { hasText: "Check the dates first." }),
  ).toBeVisible();
  await expect(
    proposal.getByText("Most misses were claims filed too late."),
  ).toBeVisible();
  await proposal.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Approve this change?")).toBeVisible();
  await dialog.getByRole("button", { name: "Approve" }).click();
  await expect
    .poll(() => agentRequests)
    .toContainEqual({
      request: "POST /rounds/e2e-round/decision",
      body: {
        proposal_id: 1,
        decision: "approve",
        reason: "",
        handler: "Dana Whitfield",
      },
    });
});
