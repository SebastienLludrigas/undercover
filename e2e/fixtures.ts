import { test as base, expect, type APIRequestContext } from "@playwright/test";

/** The agent's API key the end-to-end backend is given. */
export const AGENT_KEY = "the-end-to-end-agent-key-of-at-least-32-characters";

/** Where the stand-in for the agent's AgentCore app listens. */
export const AGENT = "http://127.0.0.1:8003";

/** Where the stand-in for the Copilot's AgentCore app listens. */
export const COPILOT = "http://127.0.0.1:8007";

/** An operation's payload, as the backend sends it to the agent. */
export type Payload = Record<string, unknown> & { operation: string };

/** The payloads the stand-in for the agent was given, oldest first. */
export async function started(request: APIRequestContext): Promise<Payload[]> {
  const response = await request.get(`${AGENT}/started`);
  return (await response.json()) as Payload[];
}

/** The payloads the stand-in was given after the first `heard`, once there is
 * at least one. */
export async function sentAfter(
  request: APIRequestContext,
  heard: number,
): Promise<Payload[]> {
  let sent: Payload[] = [];
  await expect
    .poll(async () => {
      sent = (await started(request)).slice(heard);
      return sent.length;
    })
    .toBeGreaterThan(0);
  return sent;
}

/** Stop the work the stand-in for the agent was given that's still going, as
 * the agent would, so no test leaves a run or a round behind. */
export async function stopAgentWork(request: APIRequestContext) {
  await request.post(`${AGENT}/stop`);
}

/** Who made the decisions the end-to-end tests record. */
export const MAKER = "UnderCover Agent, version 1";

/** A decision as the agent records it, without its maker. */
export interface Decision {
  decision: string;
  payout: number;
  section: string;
  reason: string;
}

/** Work out a claim's payout on one emergency medical expense of the amount. */
async function calculate(
  agent: APIRequestContext,
  claimId: string,
  amount: number,
): Promise<number> {
  const line = { description: "Emergency treatment", amount, quantity: 1 };
  const response = await agent.post(`/api/claims/${claimId}/payout`, {
    data: {
      benefit: "emergency_medical",
      lines: [{ ...line, kind: "expense", nights: 0, hours: 0 }],
      paid_by_others: 0,
    },
  });
  const { payout } = (await response.json()) as { payout: number };
  return payout;
}

/** More than any plan's deductible, so a calculation of an expense this much
 * above the payout shows the whole deductible. */
const ABOVE_ANY_DEDUCTIBLE = 1000;

/** Record a decision on a claim in progress through the API, as the agent does,
 * with its maker. An approval first works out its payout by the brief's recipe:
 * an emergency medical expense whose calculation shows the plan's deductible,
 * then one of the payout plus the deductible. The suite's one way to record a
 * decision. */
export async function decide(
  agent: APIRequestContext,
  claimId: string,
  decision: Decision,
) {
  if (decision.decision === "approve") {
    const amount = decision.payout + ABOVE_ANY_DEDUCTIBLE;
    const deductible = amount - (await calculate(agent, claimId, amount));
    await calculate(agent, claimId, decision.payout + deductible);
  }
  return agent.post(`/api/claims/${claimId}/decision`, {
    data: { ...decision, decided_by: MAKER },
  });
}

/** Playwright's test, with `agent`: requests from the agent's side, which carry
 * its key. The browser never sends it, so the dashboard is tested as a handler. */
export const test = base.extend<{ agent: APIRequestContext }>({
  agent: async ({ playwright, baseURL }, use) => {
    const agent = await playwright.request.newContext({
      baseURL,
      extraHTTPHeaders: { "X-API-Key": AGENT_KEY },
    });
    await use(agent);
    await agent.dispose();
  },
});
