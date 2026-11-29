import { act, cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Claim, Step } from "./api";
import { App } from "./App";
import { CLAIM, later, ROUTES, settle, stubApi } from "./fixtures";
import { REFRESH_MS } from "./useResource";

const CALL: Step = {
  step_id: 1,
  kind: "tool_call",
  content: JSON.stringify({ name: "get_claim", args: {} }),
  created_at: "2026-10-22T10:00:00+00:00",
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function routes(claim: Partial<Claim>, steps: Step[] = []) {
  return {
    ...ROUTES,
    "/claims/CLM-1002": { ...CLAIM, ...claim },
    "/claims/CLM-1002/steps": steps,
  };
}

function renderClaim() {
  render(
    <MemoryRouter initialEntries={["/claims/CLM-1002"]}>
      <App />
    </MemoryRouter>,
  );
}

it.each([
  "/claims/CLM-1002/steps",
  "/customers/CUS-3002/claims",
  "/policies/POL-2002",
])(
  "shows the claim once %s has come too, so that nothing moves",
  async (path) => {
    const api: Record<string, unknown> = routes({});
    const held = later();
    stubApi({ ...api, [path]: held.response });
    renderClaim();
    await settle();
    expect(screen.queryByRole("heading", { name: "Documents" })).toBeNull();
    held.answer(api[path]);
    expect(
      await screen.findByRole("heading", { name: "Documents" }),
    ).toBeDefined();
  },
);

it("refreshes the claim and its steps while the agent works", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const api = routes({ status: "waiting" });
  stubApi(api);
  renderClaim();
  expect(await screen.findByText("No steps yet.")).toBeDefined();
  expect(screen.getByText("No decision yet.")).toBeDefined();

  Object.assign(api, routes({ status: "in_progress" }, [CALL]));
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
  expect(screen.getAllByText("In progress").length).toBeGreaterThan(0);
  expect(screen.getByText("Calls")).toBeDefined();
});

it("stops refreshing a claim that doesn't exist", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const fetch = stubApi();
  render(
    <MemoryRouter initialEntries={["/claims/CLM-9999"]}>
      <App />
    </MemoryRouter>,
  );
  expect(await screen.findByText("Claim not found")).toBeDefined();
  const calls = fetch.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS * 3));
  expect(fetch.mock.calls).toHaveLength(calls);
});

it("shows a failure and a claim left for a handler", async () => {
  const failure: Step = {
    step_id: 1,
    kind: "error",
    content: "the agent finished without a decision",
    created_at: "2026-10-22T10:00:00+00:00",
  };
  stubApi(routes({ status: "left_for_handler", attempts: 2 }, [failure]));
  renderClaim();
  expect(
    await screen.findByText("Failed: the agent finished without a decision"),
  ).toBeDefined();
  const heading = screen.getByRole("heading", { level: 1 });
  expect(within(heading).getByText("Left for a handler").className).toBe(
    "badge status-left_for_handler",
  );
});
