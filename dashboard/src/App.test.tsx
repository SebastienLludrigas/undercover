import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { stubApi } from "./fixtures";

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

it("shows the queue with counts by status", async () => {
  stubApi();
  renderAt("/");
  expect(await screen.findByText("Suitcase lost")).toBeDefined();
  expect(screen.getAllByRole("row")).toHaveLength(3);
  const counts = screen.getByRole("list", { name: "Claims by status" });
  expect(counts.textContent).toBe(
    "Waiting1In progress0Waiting for sign-off0Decided1Left for a handler0",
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
  expect(await screen.findByText("Claim not found")).toBeDefined();
});

it("shows the instructions for the queue and a claim, read only", async () => {
  stubApi();
  renderAt("/");
  fireEvent.click(screen.getByRole("link", { name: "Instructions" }));
  expect(
    await screen.findByRole("heading", { name: "Running the queue" }),
  ).toBeDefined();
  expect(screen.getByText(/hand each claim to work_claim/)).toBeDefined();
  expect(
    screen.getByRole("heading", { name: "Working a claim" }),
  ).toBeDefined();
  expect(screen.getByText(/from the sections you read/)).toBeDefined();
  const page = within(screen.getByRole("main"));
  expect(page.queryByRole("textbox")).toBeNull();
  expect(page.queryByRole("button")).toBeNull();
});

it("says when the backend can't be reached", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  renderAt("/");
  expect(
    await screen.findByText("The backend could not be reached."),
  ).toBeDefined();
});
