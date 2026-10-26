import { act, cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Run } from "./api";
import { App } from "./App";
import { QUEUE, ROUTES, stubApi } from "./fixtures";
import { REFRESH_MS } from "./useResource";

const RUN: Run = {
  run_id: "run-1",
  cap: 4,
  todos: [
    { content: "CLM-1001 Maya Patel, trip delay", status: "done" },
    { content: "CLM-1002 Tom Reyes, baggage", status: "in_progress" },
    { content: "CLM-1003 Lena Ortiz, medical", status: "to_do" },
    { content: "CLM-1004 Sam Cole, baggage", status: "left_for_handler" },
  ],
  summary: null,
  started_at: "2026-10-26T20:00:00+00:00",
  finished_at: null,
  remaining: ["CLM-1003"],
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
  return within(await screen.findByRole("region", { name: "Current run" }));
}

it("says when there are no runs yet", async () => {
  stubApi();
  renderQueue();
  const panel = await runPanel();
  expect(await panel.findByText("No runs yet.")).toBeDefined();
});

it("puts the current run above the claims table", async () => {
  stubApi({ ...ROUTES, "/runs/latest": RUN });
  renderQueue();
  const panel = await screen.findByRole("region", { name: "Current run" });
  const table = await screen.findByRole("table");
  expect(
    panel.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("shows the run's to-do list with a badge on each item", async () => {
  stubApi({ ...ROUTES, "/runs/latest": RUN });
  renderQueue();
  const panel = await runPanel();
  expect(await panel.findByText(/at most 4 claims/)).toBeDefined();
  const items = panel.getAllByRole("listitem");
  expect(items.map((item) => item.textContent)).toEqual([
    "DoneCLM-1001 Maya Patel, trip delay",
    "In progressCLM-1002 Tom Reyes, baggage",
    "To doCLM-1003 Lena Ortiz, medical",
    "Left for a handlerCLM-1004 Sam Cole, baggage",
  ]);
  expect(panel.getByText("Left for a handler").className).toBe(
    "badge todo-left_for_handler",
  );
  expect(panel.queryByText(/finished/)).toBeNull();
});

it("shows the summary once the run has finished", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const api = { ...ROUTES, "/runs/latest": RUN };
  stubApi(api);
  renderQueue();
  const panel = await runPanel();
  expect(await panel.findByText(/at most 4 claims/)).toBeDefined();

  Object.assign(api, {
    "/runs/latest": {
      ...RUN,
      summary: "Three claims decided and one left for a handler.",
      finished_at: "2026-10-26T20:05:00+00:00",
    },
  });
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
  expect(
    panel.getByText("Three claims decided and one left for a handler."),
  ).toBeDefined();
  expect(panel.getByText(/finished/)).toBeDefined();
});

it("says when a run has no to-do items yet", async () => {
  stubApi({ ...ROUTES, "/runs/latest": { ...RUN, cap: 1, todos: [] } });
  renderQueue();
  const panel = await runPanel();
  expect(await panel.findByText("No to-do items yet.")).toBeDefined();
  expect(panel.getByText(/at most 1 claim$/)).toBeDefined();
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
