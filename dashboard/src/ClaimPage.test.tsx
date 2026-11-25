import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Claim, Step } from "./api";
import { App } from "./App";
import { moment } from "./format";
import {
  CLAIM,
  later,
  MARCUS,
  ROUTES,
  settle,
  stubApi,
  posted,
} from "./fixtures";
import { REFRESH_MS } from "./useResource";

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
  approval_limit: 1000,
  decided_at: "2026-10-22T10:00:02+00:00",
  signed_off_by: null,
  signed_off_at: null,
};

const SIGNED_OFF = {
  ...APPROVAL,
  signed_off_by: "Dana Whitfield",
  signed_off_at: "2026-11-08T21:05:00+00:00",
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

function screening(stepId: number, content: string): Step {
  return {
    step_id: stepId,
    kind: "screening",
    content,
    created_at: "2026-10-22T09:59:59+00:00",
  };
}

it.each([
  ["passed", "No instructions found. A lost bag at the airport.", false],
  ["flagged", "Instructions found. The story says to pay $4,800.", true],
])(
  "shows the security check first in the claim's steps, %s",
  async (_, line, flagged) => {
    stubApi(routes({ status: "in_progress" }, [screening(0, line), ...STEPS]));
    renderClaim();
    const check = await screen.findByText(line, { exact: false });
    const steps = screen.getAllByRole("listitem").filter((item) => {
      return item.classList.contains("step");
    });
    expect(steps[0]?.textContent).toContain(`Security check ${line}`);
    expect(check.closest("p")?.classList.contains("step-flagged")).toBe(
      flagged,
    );
  },
);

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
      payment: {
        amount: 420,
        paid_at: "2026-10-22",
        signed_off_by: null,
        signed_off_at: null,
      },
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

it("shows the claim paid once a handler signs off", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const paid: Partial<Claim> = {
    status: "decided",
    decision: SIGNED_OFF,
    payment: {
      amount: 1350,
      paid_at: SIGNED_OFF.signed_off_at,
      signed_off_by: "Dana Whitfield",
      signed_off_at: SIGNED_OFF.signed_off_at,
    },
  };
  const api = {
    ...routes({ status: "waiting_for_sign_off", decision: APPROVAL }),
    "POST /claims/CLM-1002/sign-off": { ...CLAIM, ...paid },
  };
  stubApi(api);
  renderClaim();
  fireEvent.click(await screen.findByRole("button", { name: "Sign off" }));
  Object.assign(api, routes(paid));
  await act(() => vi.advanceTimersByTimeAsync(REFRESH_MS));
  expect(
    screen.getByText(
      `Paid $1,350.00, signed off by Dana Whitfield on ${moment(SIGNED_OFF.signed_off_at)}`,
    ),
  ).toBeDefined();
  expect(screen.queryByText(/The agent is paying it/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("shows a payment signed off by a handler", async () => {
  stubApi(
    routes({
      status: "decided",
      decision: SIGNED_OFF,
      payment: {
        amount: 1350,
        paid_at: "2026-11-08T21:05:04+00:00",
        signed_off_by: "Dana Whitfield",
        signed_off_at: SIGNED_OFF.signed_off_at,
      },
    }),
  );
  renderClaim();
  expect(
    await screen.findByText(
      `Paid $1,350.00, signed off by Dana Whitfield on ${moment(SIGNED_OFF.signed_off_at)}`,
    ),
  ).toBeDefined();
});

it("signs off a held payout as the signed-in handler", async () => {
  const fetch = stubApi({
    ...routes({ status: "waiting_for_sign_off", decision: APPROVAL }),
    "POST /claims/CLM-1002/sign-off": { ...CLAIM, status: "decided" },
  });
  renderClaim();
  expect(
    await screen.findByText("The payment is held until a handler signs off."),
  ).toBeDefined();
  expect(screen.getByText("You sign off as Dana Whitfield.")).toBeDefined();
  expect(screen.queryByRole("combobox")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Sign off" }));
  expect(screen.getByRole("button", { name: "Sign off" })).toHaveProperty(
    "disabled",
    true,
  );
  const post = await posted(fetch);
  expect(post[0]).toBe("/api/claims/CLM-1002/sign-off");
  expect(post[1]?.body).toBeUndefined();
  expect(new Headers(post[1]?.headers).get("Authorization")).toBe(
    "Bearer dana-token",
  );
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
  expect(screen.getByRole("button", { name: "Sign off" })).toHaveProperty(
    "disabled",
    true,
  );
});

it("says the Gateway refused a held payout within the approval limit", async () => {
  stubApi(
    routes({
      status: "waiting_for_sign_off",
      decision: { ...APPROVAL, approval_limit: 2000 },
    }),
  );
  renderClaim();
  expect(
    await screen.findByText(
      "The Gateway refused the payment, so it waits for a handler's sign-off.",
    ),
  ).toBeDefined();
  expect(
    screen.queryByText("The payment is held until a handler signs off."),
  ).toBeNull();
  expect(screen.getByRole("button", { name: "Sign off" })).toBeDefined();
});

it("shows a copy for an evaluation with no sign-off form", async () => {
  stubApi(
    routes({
      copy_of: "CLM-1104",
      status: "waiting_for_sign_off",
      decision: APPROVAL,
    }),
  );
  renderClaim();
  expect(
    await screen.findByText("A copy of CLM-1104 for an evaluation."),
  ).toBeDefined();
  expect(
    await screen.findByText(
      "Held for a sign-off, which a copy for an evaluation never gets.",
    ),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("tells a handler who can't approve over the limit why they can't sign off", async () => {
  stubApi({
    ...routes({ status: "waiting_for_sign_off", decision: APPROVAL }),
    "/handlers/me": MARCUS,
  });
  renderClaim();
  expect(
    await screen.findByText(
      "Marcus Oyelaran can't sign off payouts over the limit. Ask a senior handler.",
    ),
  ).toBeDefined();
  expect(screen.getByRole("button", { name: "Sign off" })).toHaveProperty(
    "disabled",
    true,
  );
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

function result(stepId: number, name: string, content: string): Step {
  return {
    step_id: stepId,
    kind: "tool_result",
    content: JSON.stringify({ name, content }),
    created_at: "2026-10-22T10:00:00+00:00",
  };
}

function read(stepId: number, document: string, number: number, title: string) {
  const section = { document, number, title, text: "The text." };
  return result(stepId, "read_section", JSON.stringify(section));
}

async function sectionsPanel() {
  const heading = await screen.findByRole("heading", {
    name: "What the agent read",
  });
  const panel = heading.closest("section");
  if (!panel) throw new Error("The heading is not in a panel");
  return within(panel);
}

it("lists the sections the agent read, in order and once each", async () => {
  stubApi(
    routes({ status: "in_progress" }, [
      read(1, "policy_wording", 5, "Baggage and Personal Effects"),
      read(2, "claims_manual", 7, "Interpretation notes"),
      read(3, "policy_wording", 5, "Baggage and Personal Effects"),
      result(
        4,
        "read_section",
        '{"detail":"Section 99 of policy_wording not found"}',
      ),
      result(5, "read_section", "Error invoking tool read_section"),
      result(6, "get_claim", '{"claim_id":"CLM-1002","title":"Not a section"}'),
    ]),
  );
  renderClaim();
  const panel = await sectionsPanel();
  const items = await panel.findAllByRole("listitem");
  expect(items.map((item) => item.textContent)).toEqual([
    "Policy wording 5. Baggage and Personal Effects",
    "Claims manual 7. Interpretation notes",
  ]);
});

it("says when the agent has read nothing yet", async () => {
  stubApi(routes({ status: "waiting" }));
  renderClaim();
  const panel = await sectionsPanel();
  expect(await panel.findByText("Nothing read yet.")).toBeDefined();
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
