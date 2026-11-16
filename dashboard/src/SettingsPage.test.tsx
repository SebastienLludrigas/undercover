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
import { MARCUS, posted, ROUTES, SETTINGS, stubApi } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

function renderSettings() {
  render(
    <MemoryRouter initialEntries={["/settings"]}>
      <App />
    </MemoryRouter>,
  );
}

it("shows each setting with its unit", async () => {
  stubApi();
  renderSettings();
  expect(await screen.findByLabelText("Approval limit")).toHaveProperty(
    "value",
    "1000",
  );
  expect(screen.getByLabelText("Held-out accuracy floor")).toHaveProperty(
    "value",
    "60",
  );
  expect(screen.getByLabelText("Noise on accuracy")).toHaveProperty(
    "value",
    "10",
  );
  expect(screen.getByLabelText("Tolerance on cost per claim")).toHaveProperty(
    "value",
    "100",
  );
  expect(screen.getByLabelText("Spending limit for each round")).toHaveProperty(
    "value",
    "0.5",
  );
  expect(screen.getAllByText("%").length).toBeGreaterThan(0);
});

it("lists the models allowed with their prices, read only", async () => {
  stubApi();
  renderSettings();
  const table = within(
    await screen.findByRole("table", { name: "Models allowed" }),
  );
  const row = table.getByRole("row", { name: /gpt-6-luna/ });
  expect(row.textContent).toContain("none, low, medium");
  expect(row.textContent).toContain("$0.10");
  expect(row.textContent).toContain("$0.50");
});

it("saves a change after the handler confirms it", async () => {
  const fetch = stubApi({ ...ROUTES, "PUT /settings": SETTINGS });
  renderSettings();
  const field = await screen.findByLabelText("Claim agents at once");
  fireEvent.change(field, { target: { value: "10" } });
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.getByText("Claim agents at once: 25 to 10")).toBeDefined();
  expect(fetch.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(
    false,
  );
  fireEvent.click(dialog.getByRole("button", { name: "Save changes" }));
  const [path, init] = await posted(fetch, "PUT");
  expect(path).toBe("/api/settings");
  expect(JSON.parse(init?.body as string)).toEqual({
    ...SETTINGS.values,
    round_claim_agents: 10,
  });
});

it("changes nothing when the handler cancels", async () => {
  const fetch = stubApi();
  renderSettings();
  fireEvent.change(await screen.findByLabelText("Approval limit"), {
    target: { value: "1500" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  fireEvent.click(
    within(await screen.findByRole("dialog")).getByRole("button", {
      name: "Cancel",
    }),
  );
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(fetch.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(
    false,
  );
});

it("lists the changes with who made them", async () => {
  stubApi({
    ...ROUTES,
    "/settings": {
      ...SETTINGS,
      changes: [
        {
          change_id: 1,
          key: "payout_approval_limit",
          value: 1500,
          changed_by: "Dana Whitfield",
          changed_at: "2026-11-16T10:00:00+00:00",
        },
      ],
    },
  });
  renderSettings();
  const table = within(await screen.findByRole("table", { name: "Changes" }));
  const row = table.getAllByRole("row")[1];
  expect(row.textContent).toContain("Approval limit");
  expect(row.textContent).toContain("$1,500.00");
  expect(row.textContent).toContain("Dana Whitfield");
});

it("is read only for a handler who can't approve over the limit, and says why", async () => {
  stubApi({ ...ROUTES, "/handlers/me": MARCUS });
  renderSettings();
  expect(
    await screen.findByText(
      "Marcus Oyelaran can't change the settings: only a handler who can sign off payouts over the limit can.",
    ),
  ).toBeDefined();
  expect(screen.getByLabelText("Approval limit")).toHaveProperty(
    "disabled",
    true,
  );
  expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
});

it("sets the appearance, which the browser remembers", async () => {
  stubApi();
  renderSettings();
  fireEvent.click(await screen.findByRole("radio", { name: "Dark" }));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("theme")).toBe("dark");
  fireEvent.click(screen.getByRole("radio", { name: "Same as the computer" }));
  expect(document.documentElement.dataset.theme).toBeUndefined();
  expect(localStorage.getItem("theme")).toBeNull();
});
