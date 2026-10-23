import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Claim, Step } from "./api";
import { App } from "./App";
import { CLAIM, ROUTES, stubApi } from "./fixtures";
import { REFRESH_MS } from "./useResource";

const HANDLERS = [
  { handler_id: "HND-01", name: "Dana Whitfield", role: "Senior" },
  { handler_id: "HND-03", name: "Priya Raman", role: "Handler" },
];

const STEPS: Step[] = [
  {
    step_id: 1,
    kind: "tool_call",
    content: JSON.stringify({
      name: "get_claim",
      args: { claim_id: "CLM-1002" },
    }),
    created_at: "2026-10-22T10:00:00+00:00",
  },
  {
    step_id: 2,
    kind: "tool_result",
    content: JSON.stringify({
      name: "get_claim",
      content: '{"claim_id":"CLM-1002","story":"Lost bag"}',
    }),
    created_at: "2026-10-22T10:00:01+00:00",
  },
  {
    step_id: 3,
    kind: "message",
    content: "Approved for $400.00 under section 5.",
    created_at: "2026-10-22T10:00:02+00:00",
  },
];

const APPROVAL = {
  decision: "approve" as const,
  payout: 1350,
  section: "5. Baggage and Personal Effects",
  reason: "The bag was lost by the carrier.",
  decided_at: "2026-10-22T10:00:02+00:00",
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
    "/handlers": HANDLERS,
  };
}

function renderClaim() {
  render(
    <MemoryRouter initialEntries={["/claims/CLM-1002"]}>
      <App />
    </MemoryRouter>,
  );
}

it("shows each kind of step", async () => {
  stubApi(routes({ status: "in_progress" }, STEPS));
  renderClaim();
  expect(await screen.findByText("Calls")).toBeDefined();
  expect(screen.getByText("claim_id")).toBeDefined();
  expect(
    screen.getByText("Approved for $400.00 under section 5."),
  ).toBeDefined();
  const result = screen.getByText("Result of").closest("details");
  expect(result?.open).toBe(false);
  fireEvent.click(screen.getByText("Result of"));
  expect(result?.open).toBe(true);
  expect(result?.textContent).toContain('"story": "Lost bag"');
});

it("refreshes the claim and its steps while the agent works", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const api = routes({ status: "waiting" });
  stubApi(api);
  renderClaim();
  expect(await screen.findByText("No steps yet.")).toBeDefined();
  expect(screen.getByText("No decision yet.")).toBeDefined();

  Object.assign(api, routes({ status: "in_progress" }, STEPS.slice(0, 1)));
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

it("shows a paid approval", async () => {
  stubApi(
    routes({
      status: "decided",
      decision: { ...APPROVAL, payout: 420 },
      payment: { amount: 420, paid_at: "2026-10-22", signed_off_by: null },
    }),
  );
  renderClaim();
  expect(await screen.findByText("Paid $420.00")).toBeDefined();
  expect(screen.getAllByText("Approved").length).toBeGreaterThan(0);
  expect(
    screen.getByText("Section 5. Baggage and Personal Effects"),
  ).toBeDefined();
});

it("shows an approval that is not paid yet", async () => {
  stubApi(
    routes({ status: "decided", decision: { ...APPROVAL, payout: 420 } }),
  );
  renderClaim();
  expect(await screen.findByText("Not paid yet.")).toBeDefined();
});

it("shows a decline without a payment", async () => {
  stubApi(
    routes({
      status: "decided",
      decision: { ...APPROVAL, decision: "decline", payout: 0 },
    }),
  );
  renderClaim();
  expect(await screen.findByText("Declined")).toBeDefined();
  expect(screen.queryByText(/Paid|Not paid/)).toBeNull();
});

it("shows a payment signed off by a handler", async () => {
  stubApi(
    routes({
      status: "decided",
      decision: APPROVAL,
      payment: {
        amount: 1350,
        paid_at: "2026-10-22",
        signed_off_by: "Dana Whitfield",
      },
    }),
  );
  renderClaim();
  expect(
    await screen.findByText("Paid $1,350.00, signed off by Dana Whitfield"),
  ).toBeDefined();
});

it("signs off a held payout as the chosen handler", async () => {
  const fetch = stubApi({
    ...routes({ status: "waiting_for_sign_off", decision: APPROVAL }),
    "POST /claims/CLM-1002/sign-off": { ...CLAIM, status: "decided" },
  });
  renderClaim();
  expect(
    await screen.findByText("The payment is held until a handler signs off."),
  ).toBeDefined();
  fireEvent.change(await screen.findByLabelText("Handler"), {
    target: { value: "HND-03" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign off" }));
  expect(screen.getByRole("button", { name: "Sign off" })).toHaveProperty(
    "disabled",
    true,
  );
  const post = fetch.mock.calls.find(([, init]) => init?.method === "POST");
  expect(post?.[0]).toBe("/api/claims/CLM-1002/sign-off");
  expect(post?.[1]?.body).toBe(JSON.stringify({ handler_id: "HND-03" }));
});

it("shows the backend's reason when a sign-off is refused", async () => {
  stubApi({
    ...routes({ status: "waiting_for_sign_off", decision: APPROVAL }),
    "POST /claims/CLM-1002/sign-off": Response.json(
      { detail: "Priya Raman can't sign off payouts over the limit" },
      { status: 403 },
    ),
  });
  renderClaim();
  fireEvent.click(await screen.findByRole("button", { name: "Sign off" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Priya Raman can't sign off payouts over the limit",
  );
  expect(screen.getByRole("button", { name: "Sign off" })).toHaveProperty(
    "disabled",
    false,
  );
});
