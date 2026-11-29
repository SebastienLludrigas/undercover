import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { DANA, later, ROUTES, stubApi } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderAt(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

it("shows a loader while it finds who is signed in", async () => {
  const handler = later();
  stubApi({ ...ROUTES, "/handlers/me": handler.response });
  renderAt("/");
  expect(await screen.findByRole("status", { name: "Loading" })).toBeDefined();
  handler.answer(DANA);
  expect(await screen.findByText("Suitcase lost")).toBeDefined();
  expect(screen.queryByRole("status", { name: "Loading" })).toBeNull();
});

it("shows a loader under the page's title while its parts come", async () => {
  const dispatch = later();
  stubApi({ ...ROUTES, "/dispatches/latest": dispatch.response });
  renderAt("/");
  expect(
    await screen.findByRole("heading", { level: 1, name: "Claims queue" }),
  ).toBeDefined();
  expect(screen.getByRole("status", { name: "Loading" })).toBeDefined();
  dispatch.answer(null);
  expect(await screen.findByText("Suitcase lost")).toBeDefined();
  expect(screen.queryByRole("status", { name: "Loading" })).toBeNull();
});

it("shows the queue with counts by status", async () => {
  stubApi();
  renderAt("/");
  expect(await screen.findByText("Suitcase lost")).toBeDefined();
  expect(screen.getAllByRole("row")).toHaveLength(3);
  const counts = screen.getByRole("list", { name: "Claims by status" });
  expect(counts.textContent).toBe(
    "Waiting1In progress0Waiting for sign-off0Sent back0Decided1Left for a handler0",
  );
  expect(screen.getAllByText("$420.00")).toHaveLength(2);
  expect(screen.getByText("Approved")).toBeDefined();
  expect(screen.getByText("Jun 24, 2026")).toBeDefined();
});

it("opens a claim from the queue", async () => {
  stubApi();
  renderAt("/");
  fireEvent.click(await screen.findByRole("link", { name: "CLM-1002" }));
  expect(await screen.findByText(/The airline lost my suitcase/)).toBeDefined();
});

it("shows a claim with its items, documents, policy and history", async () => {
  stubApi();
  renderAt("/claims/CLM-1002");
  expect(await screen.findByText("$1,150.00")).toBeDefined();
  expect(screen.getByText("Bag not delivered.")).toBeDefined();
  expect(await screen.findByText("Electronics plus")).toBeDefined();
  expect(screen.getByText("Tom Reyes, Ana Reyes")).toBeDefined();
  expect(screen.getByText("$2,400.00")).toBeDefined();
  expect(await screen.findByText("CLM-0300")).toBeDefined();
  expect(screen.getByText(/Train delayed overnight/)).toBeDefined();
});

it("says when a claim does not exist", async () => {
  stubApi();
  renderAt("/claims/CLM-9999");
  expect(
    await screen.findByRole("heading", { level: 1, name: "Claim not found" }),
  ).toBeDefined();
  expect(screen.getByText(/There's no claim CLM-9999/)).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: "Back to the queue" })
      .getAttribute("href"),
  ).toBe("/");
});

it("says when the backend can't be reached", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  renderAt("/");
  expect(
    await screen.findByText(/The backend could not be reached/),
  ).toBeDefined();
});

it("shows the queue as where you are on a claim's page", async () => {
  stubApi();
  renderAt("/claims/CLM-1002");
  const queue = await screen.findByRole("link", { name: "Queue" });
  expect(queue.getAttribute("aria-current")).toBe("page");
  expect(
    screen
      .getByRole("link", { name: "Scoreboard" })
      .getAttribute("aria-current"),
  ).toBeNull();
});
