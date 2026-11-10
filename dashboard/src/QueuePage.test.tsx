import { act, cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Run } from "./api";
import { App } from "./App";
import { QUEUE, ROUTES, stubApi } from "./fixtures";
import { REFRESH_MS } from "./useResource";

const DISPATCH: Run = {
  run_id: "run-1",
  kind: "dispatch",
  n: 3,
  model: "openai/gpt-6-luna",
  reasoning_effort: "low",
  status: "running",
  started_at: "2026-11-10T09:00:00+00:00",
  finished_at: null,
  summary: null,
  claims: [
    {
      claim_id: "CLM-1001",
      status: "decided",
      decision: "approve",
      payout: 420,
      started_at: "2026-11-10T09:00:01+00:00",
      seconds: 41.5,
      cost: 0.0123,
    },
    {
      claim_id: "CLM-1004",
      status: "in_progress",
      decision: null,
      payout: null,
      started_at: "2026-11-10T09:00:01+00:00",
      seconds: 12,
      cost: 0.004,
    },
    {
      claim_id: "CLM-1002",
      status: "waiting",
      decision: null,
      payout: null,
      started_at: null,
      seconds: 0,
      cost: 0,
    },
  ],
  cost: 0.0163,
  seconds: null,
};

const FINISHED: Run = {
  ...DISPATCH,
  status: "finished",
  finished_at: "2026-11-10T09:05:00+00:00",
  seconds: 300,
  summary: {
    approved: 2,
    declined: 1,
    referred: 1,
    waiting_for_sign_off: [{ claim_id: "CLM-1004", payout: 2240 }],
    left_for_handler: ["CLM-1005"],
    unfinished: ["CLM-1006", "CLM-1007"],
  },
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function renderQueue() {
  render(
    <MemoryRouter initialEntries={["/"]}>
      <App />
    </MemoryRouter>,
  );
}

async function runPanel() {
  return within(await screen.findByRole("region", { name: "Latest dispatch" }));
}

it("says when there are no dispatches yet", async () => {
  stubApi();
  renderQueue();
  const panel = await runPanel();
  expect(await panel.findByText("No dispatches yet.")).toBeDefined();
});

it("puts the latest dispatch above the claims table", async () => {
  stubApi({ ...ROUTES, "/dispatches/latest": DISPATCH });
  renderQueue();
  const panel = await screen.findByRole("region", { name: "Latest dispatch" });
  const table = await screen.findByRole("table");
  expect(
    panel.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("shows each of the dispatch's claims and where it stands", async () => {
  stubApi({ ...ROUTES, "/dispatches/latest": DISPATCH });
  renderQueue();
  const panel = await runPanel();
  const claims = await panel.findByRole("list", { name: "Dispatched claims" });
  expect(
    within(claims)
      .getAllByRole("listitem")
      .map((item) => item.textContent),
  ).toEqual([
    "CLM-1001DecidedApproved$420.00",
    "CLM-1004In progress",
    "CLM-1002Waiting",
  ]);
  expect(
    within(claims).getByRole("link", { name: "CLM-1004" }).getAttribute("href"),
  ).toBe("/claims/CLM-1004");
  expect(panel.queryByText(/approved,/)).toBeNull();
});

it("shows the summary in sentences once the dispatch has finished", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const api = { ...ROUTES, "/dispatches/latest": DISPATCH };
  stubApi(api);
  renderQueue();
  const panel = await runPanel();
  expect(await panel.findByText("CLM-1004")).toBeDefined();

  Object.assign(api, { "/dispatches/latest": FINISHED });
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
  const summary = await panel.findByRole("list", { name: "Summary" });
  expect(
    within(summary)
      .getAllByRole("listitem")
      .map((item) => item.textContent),
  ).toEqual([
    "2 approved, 1 declined, and 1 referred.",
    "Waiting for a sign-off: CLM-1004 for $2,240.00.",
    "Left for a handler: CLM-1005.",
    "Not finished, for the next dispatch: CLM-1006 and CLM-1007.",
  ]);
});

it("leaves out the empty parts of a summary", async () => {
  const summary = {
    approved: 1,
    declined: 0,
    referred: 0,
    waiting_for_sign_off: [],
    left_for_handler: [],
    unfinished: [],
  };
  stubApi({ ...ROUTES, "/dispatches/latest": { ...FINISHED, summary } });
  renderQueue();
  const panel = await runPanel();
  const found = await panel.findByRole("list", { name: "Summary" });
  expect(within(found).getAllByRole("listitem")).toHaveLength(1);
});

it("says when a dispatch had no claims to work", async () => {
  stubApi({ ...ROUTES, "/dispatches/latest": { ...FINISHED, claims: [] } });
  renderQueue();
  const panel = await runPanel();
  expect(await panel.findByText("No claims to work.")).toBeDefined();
});

it("counts the claims left for a handler", async () => {
  const left = { ...QUEUE[1], status: "left_for_handler" as const };
  stubApi({ ...ROUTES, "/claims": [QUEUE[0], left] });
  renderQueue();
  const counts = await screen.findByRole("list", { name: "Claims by status" });
  expect(within(counts).getByText("Left for a handler")).toBeDefined();
  expect(counts.textContent).toContain("Left for a handler1");
  const row = screen.getByRole("link", { name: "CLM-1002" }).closest("tr");
  expect(row && within(row).getByText("Left for a handler").className).toBe(
    "badge status-left_for_handler",
  );
});
