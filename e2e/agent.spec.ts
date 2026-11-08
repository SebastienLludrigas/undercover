import { expect, test, type APIRequestContext } from "@playwright/test";
import { createServer, type Server } from "node:http";

/** The requests the stand-in for the agent's service gets, such as
 * `POST /claims/CLM-1020/resume`. */
const agentRequests: string[] = [];
let agent: Server;

test.beforeAll(async () => {
  agent = createServer((request, response) => {
    agentRequests.push(`${request.method ?? ""} ${request.url ?? ""}`);
    response.writeHead(202).end();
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
  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.locator("h1").getByText("In progress")).toBeVisible();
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
  await expect(page.locator("h1").getByText("In progress")).toBeVisible();
  await expect(page.getByText("Signed off by Dana Whitfield on")).toBeVisible();
  await expect
    .poll(() => agentRequests)
    .toContain("POST /claims/CLM-1020/resume");

  await request.post(`${api}/payment`, { data: { amount: 1350 } });
  await expect(page.locator("h1").getByText("Decided")).toBeVisible();
  await expect(
    page.getByText(/^Paid \$1,350\.00, signed off by Dana Whitfield on .+/),
  ).toBeVisible();
});

test("the queue page follows a run", async ({ page, request }) => {
  await page.goto("/");
  const panel = page.getByRole("region", { name: "Current run" });
  await expect(panel).toBeVisible();

  const todos = (statuses: string[]) => ({
    todos: ["CLM-1005", "CLM-1006", "CLM-1007"].map((claimId, index) => ({
      content: claimId,
      status: statuses[index],
    })),
  });
  await request.post("/api/runs", { data: { run_id: "e2e-queue", cap: 3 } });
  await request.put("/api/runs/e2e-queue/todos", {
    data: todos(["to_do", "to_do", "to_do"]),
  });
  await expect(panel.getByText("To do")).toHaveCount(3);

  await request.put("/api/runs/e2e-queue/todos", {
    data: todos(["done", "in_progress", "left_for_handler"]),
  });
  await request.post("/api/runs/e2e-queue/finish", {
    data: { summary: "One claim decided, one left for a handler." },
  });
  await expect(panel.getByText("Done", { exact: true })).toBeVisible();
  await expect(panel.getByText("In progress", { exact: true })).toBeVisible();
  await expect(
    panel.getByText("Left for a handler", { exact: true }),
  ).toBeVisible();
  await expect(panel.getByText("To do")).toHaveCount(0);
  await expect(
    panel.getByText("One claim decided, one left for a handler."),
  ).toBeVisible();
});

test("a claim page shows what the agent read and its failures", async ({
  page,
  request,
}) => {
  const api = "/api/claims/CLM-1005";
  await start(request, "CLM-1005", "e2e-3");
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
    data: { thread_id: "e2e-3-again", run_id: "e2e-3" },
  });
  await request.post(`${api}/failure`, { data: { error } });
  await expect(page.getByText(`Failed: ${error}`)).toHaveCount(2);
  await expect(
    page.locator("h1").getByText("Left for a handler"),
  ).toBeVisible();
});
