import { expect, type APIRequestContext } from "@playwright/test";
import { decide, sentAfter, started, stopAgentWork, test } from "./fixtures";

test.afterEach(async ({ request }) => {
  await stopAgentWork(request);
});

interface StartedRun {
  kind: string;
  n: number;
  status: string;
  eval_set: string | null;
  tiny: boolean | null;
}

/** Start a claim in no run, as the agent does when it works one claim. */
async function start(
  agent: APIRequestContext,
  claimId: string,
  threadId: string,
) {
  await agent.post(`/api/claims/${claimId}/start`, {
    data: { thread_id: threadId, run_id: null },
  });
}

const decision = (payout: number) => ({
  decision: "approve",
  payout,
  section: "7. Emergency Medical",
  reason: "The treatment was necessary and covered.",
});

test("the claim page follows the agent at work", async ({ page, agent }) => {
  await page.goto("/claims/CLM-1003");
  await expect(page.getByText("No decision yet.")).toBeVisible();

  const api = "/api/claims/CLM-1003";
  await start(agent, "CLM-1003", "e2e-1-thread");
  const check = "No instructions found. The customer describes an emergency.";
  await agent.post(`${api}/steps`, {
    data: { kind: "screening", content: check },
  });
  await agent.post(`${api}/steps`, {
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
  await expect(page.locator(".steps > li").first()).toContainText(
    `Security check ${check}`,
  );

  await agent.post(`${api}/steps`, {
    data: { kind: "message", content: "Approved for $900.00." },
  });
  await expect(page.getByText("Approved for $900.00.")).toBeVisible();

  await decide(agent, "CLM-1003", decision(900));
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.locator("h1").getByText("In progress")).toBeVisible();
  await agent.post(`${api}/payment`, { data: { amount: 900 } });
  await expect(page.locator("h1").getByText("Decided")).toBeVisible();
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.getByText("Paid $900.00")).toBeVisible();
});

test("a handler's sign-off pays a held payout", async ({
  page,
  agent,
  request,
}) => {
  const api = "/api/claims/CLM-1020";
  await start(agent, "CLM-1020", "e2e-2-thread");
  await decide(agent, "CLM-1020", decision(1350));
  const payment = await agent.post(`${api}/payment`, {
    data: { amount: 1350 },
  });
  expect(payment.status()).toBe(403);

  await page.goto("/claims/CLM-1020");
  await expect(
    page.locator("h1").getByText("Waiting for sign-off"),
  ).toBeVisible();
  await expect(
    page.getByText("You sign off or send back as Dana Whitfield."),
  ).toBeVisible();
  await expect(page.getByRole("combobox")).toHaveCount(0);
  const heard = (await started(request)).length;
  await page.getByRole("button", { name: "Sign off" }).click();
  await expect(page.locator("h1").getByText("Decided")).toBeVisible();
  await expect(
    page.getByText(/^Paid \$1,350\.00, signed off by Dana Whitfield on .+/),
  ).toBeVisible();
  expect((await started(request)).slice(heard)).toEqual([
    { operation: "resume_claim", claim_id: "CLM-1020" },
  ]);
});

test("a handler sends a held payout back to the agent with a note", async ({
  page,
  agent,
  request,
}) => {
  const api = "/api/claims/CLM-1010";
  const note = "The airline already refunded $350. Take it off the payout.";
  await start(agent, "CLM-1010", "e2e-3-thread");
  await decide(agent, "CLM-1010", decision(1350));
  await agent.post(`${api}/payment`, { data: { amount: 1350 } });

  await page.goto("/claims/CLM-1010");
  await page.getByRole("textbox", { name: "Note for the agent" }).fill(note);
  const heard = (await started(request)).length;
  await page.getByRole("button", { name: "Send back" }).click();
  await expect(page.locator("h1").getByText("Sent back")).toBeVisible();
  await expect(
    page.getByText(
      "Sent back to the agent, which hasn't taken it up yet. The next dispatch works on it.",
    ),
  ).toBeVisible();
  const sentBack = page.getByRole("article", { name: "Sent back" });
  await expect(sentBack).toContainText("$1,350.00");
  await expect(sentBack).toContainText(note);
  await expect(sentBack).toContainText(/Sent back by Dana Whitfield on .+/);
  const step = page.locator(".steps > li").last();
  await expect(step).toContainText("Sent back by Dana Whitfield");
  await expect(step).toContainText(note);
  expect((await started(request)).slice(heard)).toEqual([
    { operation: "resume_claim", claim_id: "CLM-1010" },
  ]);

  const taken = await agent.post(`${api}/take`, { data: { run_id: null } });
  expect(taken.status()).toBe(200);
  await decide(agent, "CLM-1010", decision(1000));
  await agent.post(`${api}/payment`, { data: { amount: 1000 } });
  await expect(page.locator("h1").getByText("Decided")).toBeVisible();
  await expect(page.getByText("Paid $1,000.00")).toBeVisible();
  const current = page.locator(".panel .decision").first();
  await expect(current).toContainText("$1,000.00");
  await expect(sentBack).toContainText("$1,350.00");
  const below = await sentBack.evaluate((article) => {
    const first = document.querySelector(".panel .decision");
    return Boolean(
      first &&
      first.compareDocumentPosition(article) & Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });
  expect(below).toBe(true);
});

test("the queue page follows a dispatch", async ({ page, agent, request }) => {
  await page.goto("/");
  const panel = page.getByRole("region", { name: "Latest dispatch" });
  await expect(panel).toBeVisible();

  const heard = (await started(request)).length;
  await panel.getByRole("button", { name: "Start" }).click();
  const [payload] = await sentAfter(request, heard);
  const runId = String(payload.run_id);
  expect(payload).toEqual({ operation: "work_run", run_id: runId });
  const claimIds = ["CLM-1006", "CLM-1007", "CLM-1008"];
  await agent.put(`/api/runs/${runId}/claims`, {
    data: { claim_ids: claimIds },
  });
  const claims = panel.getByRole("list", { name: "Dispatched claims" });
  await expect(claims.getByRole("listitem")).toHaveCount(3);

  for (const claimId of claimIds) {
    await agent.post(`/api/claims/${claimId}/start`, {
      data: { thread_id: `${runId}-${claimId}`, run_id: runId },
    });
    const line = claims.getByRole("listitem").filter({ hasText: claimId });
    await expect(line.getByText("In progress")).toBeVisible();
  }
  await decide(agent, "CLM-1006", {
    decision: "refer",
    payout: 0,
    section: "4. Baggage",
    reason: "The airline's report is missing.",
  });
  await agent.post(`/api/runs/${runId}/finish`);
  await expect(
    panel.getByText("0 approved, 0 declined, and 1 referred."),
  ).toBeVisible();
  await expect(
    panel.getByText(
      "Not finished, for the next dispatch: CLM-1007 and CLM-1008.",
    ),
  ).toBeVisible();
});

test("a handler starts a dispatch, and a second while it runs is refused", async ({
  page,
  agent,
  request,
}) => {
  await page.goto("/");
  const panel = page.getByRole("region", { name: "Latest dispatch" });
  await panel.getByLabel("Claim agents at once").fill("5");
  const heard = (await started(request)).length;
  await panel.getByRole("button", { name: "Start" }).click();
  const [payload] = await sentAfter(request, heard);
  expect(payload).toEqual({ operation: "work_run", run_id: payload.run_id });
  const run = (await (
    await agent.get(`/api/runs/${String(payload.run_id)}`)
  ).json()) as StartedRun;
  expect([run.kind, run.n, run.status]).toEqual(["dispatch", 5, "running"]);
  await expect(panel.getByRole("button", { name: "Start" })).toBeEnabled();
  await expect(panel.getByRole("alert")).toHaveCount(0);

  await panel.getByRole("button", { name: "Start" }).click();
  await expect(panel.getByRole("alert")).toHaveText("A dispatch is running");
  expect(await started(request)).toHaveLength(heard + 1);
});

test("a handler starts an evaluation", async ({ page, agent, request }) => {
  await page.goto("/scoreboard");
  await page.getByLabel("Set").selectOption({ label: "Held-out set" });
  await page.getByLabel("Only its five tiny claims").check();
  await page.getByLabel("Claim agents at once").fill("5");
  const heard = (await started(request)).length;
  await page.getByRole("button", { name: "Start" }).click();
  const [payload] = await sentAfter(request, heard);
  expect(payload).toEqual({ operation: "work_run", run_id: payload.run_id });
  const run = (await (
    await agent.get(`/api/runs/${String(payload.run_id)}`)
  ).json()) as StartedRun;
  expect(run).toMatchObject({
    kind: "evaluation",
    n: 5,
    eval_set: "held_out",
    tiny: true,
    status: "running",
  });
});

const PLANS = {
  file: "plans.yaml",
  system: "Policy administration",
  owner: "Product",
  reviewed: "2026-09-01",
};
const WORDING = {
  file: "policy_wording.md",
  system: "Published policy documents",
  owner: "Legal",
  reviewed: "2026-09-01",
};

test("a claim page shows the agent's lookups, its refusals and the calculation", async ({
  page,
  agent,
}) => {
  const api = "/api/claims/CLM-1005";
  await start(agent, "CLM-1005", "e2e-3-thread");
  const lookups = [
    { tool: "get_plan", what: "the economy plan", sources: [PLANS] },
    {
      tool: "read_section",
      what: "section 4 of the policy wording",
      sources: [WORDING],
    },
  ];
  for (const lookup of lookups) {
    await agent.post(`${api}/steps`, {
      data: { kind: "lookup", content: JSON.stringify(lookup) },
    });
  }
  const refused = await decide(agent, "CLM-1005", {
    decision: "approve",
    payout: 0,
    section: "4. Passport",
    reason: "The passport was stolen.",
  });
  expect(refused.status()).toBe(422);
  const refusal = {
    tool: "record_decision",
    reason: await refused.text(),
    gateway: false,
  };
  await agent.post(`${api}/steps`, {
    data: { kind: "refusal", content: JSON.stringify(refusal) },
  });
  await decide(agent, "CLM-1005", {
    decision: "approve",
    payout: 450,
    section: "4. Passport",
    reason: "The passport was stolen.",
  });

  await page.goto("/claims/CLM-1005");
  const steps = page.locator(".steps > li");
  await expect(steps.nth(0)).toContainText("Looked up the economy plan");
  await expect(steps.nth(0)).toContainText(
    "From plans.yaml (Policy administration)",
  );
  await expect(steps.nth(2)).toHaveClass(/step-refusal/);
  await expect(steps.nth(2)).toContainText(
    "Refused record_decisionClaims manual section 14: an approval needs a payout above zero",
  );
  const used = page.locator("section", {
    has: page.getByRole("heading", { name: "Context used" }),
  });
  await expect(used.getByRole("heading", { level: 3 })).toHaveText([
    "plans.yaml",
    "policy_wording.md",
  ]);
  await expect(used.getByRole("listitem")).toHaveText([
    "the economy plan",
    "section 4 of the policy wording",
  ]);
  const record = page.locator("section", {
    has: page.getByRole("heading", { name: "Decision" }),
  });
  await expect(record.getByRole("row").last()).toHaveText("Payout$450.00");
  await expect(
    record.getByText(
      /^Decided by UnderCover Agent, version 1 on .+, under claims manual version 2026\.2$/,
    ),
  ).toBeVisible();
});

test("a claim page shows the agent's failures", async ({ page, agent }) => {
  const api = "/api/claims/CLM-1004";
  await start(agent, "CLM-1004", "e2e-4-thread");
  await page.goto("/claims/CLM-1004");
  const error = "the agent finished without a decision";
  await agent.post(`${api}/failure`, { data: { error } });
  await agent.post(`${api}/start`, {
    data: { thread_id: "e2e-4-again", run_id: null },
  });
  await agent.post(`${api}/failure`, { data: { error } });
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

test("a handler approves the improver's change", async ({
  page,
  agent,
  request,
}) => {
  const current = (await (
    await agent.get("/api/versions/current")
  ).json()) as Version;
  await page.goto("/improvement");
  const heard = (await started(request)).length;
  await page.getByRole("button", { name: "Start a round" }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Start the round" })
    .click();
  const [work] = await sentAfter(request, heard);
  const roundId = String(work.round_id);
  expect(work).toEqual({ operation: "work_round", round_id: roundId });
  const proposed = await agent.post(
    `/api/improver/rounds/${roundId}/proposals`,
    {
      data: {
        kind: "change",
        content: {
          instructions: `${current.instructions}\nCheck the dates first.`,
          model: current.model,
          reasoning_effort: current.reasoning_effort,
        },
        reason: "Most misses were claims filed too late.",
      },
    },
  );
  const { proposal_id } = (await proposed.json()) as { proposal_id: number };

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
  const reviewed = (await started(request)).length;
  await dialog.getByRole("button", { name: "Approve" }).click();
  expect(await sentAfter(request, reviewed)).toEqual([
    { operation: "carry_round_on", round_id: roundId, proposal_id },
  ]);
});
