import { test as base, type APIRequestContext } from "@playwright/test";

/** The agent's API key the end-to-end backend is given. */
export const AGENT_KEY = "the-end-to-end-agent-key-of-at-least-32-characters";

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
