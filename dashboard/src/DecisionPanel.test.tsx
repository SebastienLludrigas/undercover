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
import { CLAIM, MARCUS, ROUTES, stubApi, posted } from "./fixtures";
import { REFRESH_MS } from "./useResource";

const APPROVAL = {
  decision: "approve" as const,
  payout: 1350,
  section: "5. Baggage and Personal Effects",
  reason: "The bag was lost by the carrier.",
  approval_limit: 1000,
  calculation: {
    lines: [
      { step: "Suitcase", amount: 900 },
      { step: "Clothes", amount: 550 },
      { step: "Less the deductible", amount: -100 },
    ],
    payout: 1350,
  },
  decided_by: "UnderCover Agent, version 1",
  decided_at: "2026-10-22T10:00:02+00:00",
  manual_version: "2026.2",
  signed_off_by: null,
  signed_off_at: null,
};

const SIGNED_OFF = {
  ...APPROVAL,
  signed_off_by: "Dana Whitfield",
  signed_off_at: "2026-11-08T21:05:00+00:00",
};

const NOTE = "The Meridian Air refund of $350 was already paid.";

const SENT_BACK = {
  ...APPROVAL,
  note: NOTE,
  sent_back_by: "Dana Whitfield",
  sent_back_at: "2026-11-08T21:05:00+00:00",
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
      decision: {
        ...APPROVAL,
        decision: "decline",
        payout: 0,
        calculation: null,
      },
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
  expect(
    screen.getByText("You sign off or send back as Dana Whitfield."),
  ).toBeDefined();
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

it("tells a handler who can't approve over the limit why they can do neither", async () => {
  stubApi({
    ...routes({ status: "waiting_for_sign_off", decision: APPROVAL }),
    "/handlers/me": MARCUS,
  });
  renderClaim();
  expect(
    await screen.findByText(
      "Marcus Oyelaran can't sign off payouts over the limit or send them back. Ask a senior handler.",
    ),
  ).toBeDefined();
  for (const name of ["Sign off", "Send back"]) {
    expect(screen.getByRole("button", { name })).toHaveProperty(
      "disabled",
      true,
    );
  }
  expect(
    screen.getByRole("textbox", { name: "Note for the agent" }),
  ).toHaveProperty("disabled", true);
});

it("sends a held approval back to the agent with a note", async () => {
  const fetch = stubApi({
    ...routes({ status: "waiting_for_sign_off", decision: APPROVAL }),
    "POST /claims/CLM-1002/send-back": { ...CLAIM, status: "sent_back" },
  });
  renderClaim();
  const note = await screen.findByRole("textbox", {
    name: "Note for the agent",
  });
  fireEvent.change(note, { target: { value: NOTE } });
  fireEvent.click(screen.getByRole("button", { name: "Send back" }));
  const post = await posted(fetch);
  expect(post[0]).toBe("/api/claims/CLM-1002/send-back");
  expect(post[1]?.body).toBe(JSON.stringify({ note: NOTE }));
  expect(new Headers(post[1]?.headers).get("Authorization")).toBe(
    "Bearer dana-token",
  );
  await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
  for (const name of ["Sign off", "Send back"]) {
    expect(screen.getByRole("button", { name })).toHaveProperty(
      "disabled",
      true,
    );
  }
});

it("needs a note of up to 1,000 characters to send back", async () => {
  stubApi(routes({ status: "waiting_for_sign_off", decision: APPROVAL }));
  renderClaim();
  const note = await screen.findByRole("textbox", {
    name: "Note for the agent",
  });
  expect(note).toHaveProperty("required", true);
  expect(note).toHaveProperty("maxLength", 1000);
  const sendBack = screen.getByRole("button", { name: "Send back" });
  expect(sendBack).toHaveProperty("disabled", true);
  fireEvent.change(note, { target: { value: "   " } });
  expect(sendBack).toHaveProperty("disabled", true);
  fireEvent.change(note, { target: { value: NOTE } });
  expect(sendBack).toHaveProperty("disabled", false);
});

it("shows the backend's reason when a send back is refused", async () => {
  stubApi({
    ...routes({ status: "waiting_for_sign_off", decision: APPROVAL }),
    "POST /claims/CLM-1002/send-back": Response.json(
      { detail: "Claim CLM-1002 is decided, not waiting_for_sign_off" },
      { status: 409 },
    ),
  });
  renderClaim();
  const note = await screen.findByRole("textbox", {
    name: "Note for the agent",
  });
  fireEvent.change(note, { target: { value: NOTE } });
  fireEvent.click(screen.getByRole("button", { name: "Send back" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Claim CLM-1002 is decided, not waiting_for_sign_off",
  );
});

it("shows a claim sent back that the agent hasn't taken up yet", async () => {
  stubApi(
    routes({
      status: "sent_back",
      decision: null,
      sent_back_decisions: [SENT_BACK],
    }),
  );
  renderClaim();
  const decision = await panel("Decision");
  expect(
    decision.getByText(
      "Sent back to the agent, which hasn't taken it up yet. The next dispatch works on it.",
    ),
  ).toBeDefined();
  expect(decision.queryByText("No decision yet.")).toBeNull();
  expect(decision.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("shows each decision sent back beside the current one", async () => {
  const again = {
    ...APPROVAL,
    payout: 1000,
    reason: "The refund was taken off.",
    calculation: null,
  };
  stubApi(
    routes({
      status: "decided",
      decision: again,
      sent_back_decisions: [SENT_BACK],
    }),
  );
  renderClaim();
  const decision = await panel("Decision");
  const current = decision.getByText("The refund was taken off.");
  const sentBack = decision.getByRole("article", { name: "Sent back" });
  expect(
    current.compareDocumentPosition(sentBack) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  const kept = within(sentBack);
  expect(kept.getByText("Approved")).toBeDefined();
  expect(kept.getByText("$1,350.00")).toBeDefined();
  expect(
    kept.getByText("Section 5. Baggage and Personal Effects"),
  ).toBeDefined();
  expect(kept.getByText("The bag was lost by the carrier.")).toBeDefined();
  expect(kept.getByText(NOTE)).toBeDefined();
  expect(
    kept.getByText(
      `Sent back by Dana Whitfield on ${moment(SENT_BACK.sent_back_at)}`,
    ),
  ).toBeDefined();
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

async function panel(name: string) {
  const heading = await screen.findByRole("heading", { name, level: 2 });
  const found = heading.closest("section");
  if (!found) throw new Error("The heading is not in a panel");
  return within(found);
}

it("shows the whole decision record, with the calculation line by line", async () => {
  stubApi(
    routes({
      status: "decided",
      decision: SIGNED_OFF,
      payment: {
        amount: 1350,
        paid_at: "2026-11-08T21:05:00+00:00",
        signed_off_by: "Dana Whitfield",
        signed_off_at: "2026-11-08T21:05:00+00:00",
      },
    }),
  );
  renderClaim();
  const record = await panel("Decision");
  const rows = record.getAllByRole("row").map((row) => row.textContent);
  expect(rows).toEqual([
    "Suitcase$900.00",
    "Clothes$550.00",
    "Less the deductible-$100.00",
    "Payout$1,350.00",
  ]);
  expect(
    record.getByText(
      `Decided by UnderCover Agent, version 1 on ${moment(APPROVAL.decided_at)}, under claims manual version 2026.2`,
    ),
  ).toBeDefined();
  expect(
    record.getByText(
      `Paid $1,350.00, signed off by Dana Whitfield on ${moment(SIGNED_OFF.signed_off_at)}`,
    ),
  ).toBeDefined();
});

it("shows no calculation for a decline", async () => {
  stubApi(
    routes({
      status: "decided",
      decision: {
        ...APPROVAL,
        decision: "decline",
        payout: 0,
        calculation: null,
      },
    }),
  );
  renderClaim();
  const record = await panel("Decision");
  expect(record.queryAllByRole("row")).toHaveLength(0);
  expect(
    record.getByText(/^Decided by UnderCover Agent, version 1 on/),
  ).toBeDefined();
});
