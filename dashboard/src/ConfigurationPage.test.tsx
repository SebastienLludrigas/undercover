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
import { ROUTES, stubApi, VERSION_1, VERSION_2 } from "./fixtures";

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

it("opens from the header in place of the instructions", async () => {
  stubApi();
  renderAt("/");
  const nav = within(await screen.findByRole("navigation"));
  expect(nav.queryByRole("link", { name: "Instructions" })).toBeNull();
  fireEvent.click(nav.getByRole("link", { name: "Configuration" }));
  expect(
    await screen.findByRole("heading", { level: 1, name: "Configuration" }),
  ).toBeDefined();
});

it("shows the current version, read only", async () => {
  stubApi();
  renderAt("/configuration");
  const current = within(
    await screen.findByRole("region", { name: "Current version" }),
  );
  expect(current.getByText("Version 1")).toBeDefined();
  expect(current.getByText("Current")).toBeDefined();
  expect(current.getAllByText("openai/gpt-6-luna").length).toBeGreaterThan(0);
  expect(current.getByText(/from the sections you read/)).toBeDefined();
  const page = within(screen.getByRole("main"));
  expect(page.queryByRole("textbox")).toBeNull();
});

it("lists the versions with their status, and shows what one changed", async () => {
  stubApi({
    ...ROUTES,
    "/configuration": [VERSION_2, { ...VERSION_1, current: true }],
  });
  renderAt("/configuration");
  const table = within(await screen.findByRole("table", { name: "Versions" }));
  const rows = table.getAllByRole("row").slice(1);
  expect(rows.map((row) => row.textContent)).toEqual([
    expect.stringContaining("Rolled back"),
    expect.stringContaining("Current"),
  ]);
  fireEvent.click(
    table.getByRole("button", { name: "What changed in version 2" }),
  );
  const change = within(screen.getByRole("region", { name: "Version 2" }));
  expect(change.getByText("Changed from version 1")).toBeDefined();
  expect(change.getByText("Check the dates.").closest("ins")).not.toBeNull();
  expect(change.getByText("low")).toBeDefined();
  expect(change.getByText("medium")).toBeDefined();
  expect(change.getByText(/no score improved/)).toBeDefined();
});

it("says what to do when the configuration can't be loaded", async () => {
  stubApi({ ...ROUTES, "/configuration": Response.error() });
  renderAt("/configuration");
  expect(
    await screen.findByText(/The backend could not be reached/),
  ).toBeDefined();
});
