import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { Step } from "./api";
import { App } from "./App";
import { CLAIM, ROUTES, stubApi } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function routes(steps: Step[], status = "in_progress") {
  return {
    ...ROUTES,
    "/claims/CLM-1002": { ...CLAIM, status },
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

it("shows each kind of step", async () => {
  stubApi(routes(STEPS));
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
    stubApi(routes([screening(0, line), ...STEPS]));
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

const SOURCES = {
  plans: {
    file: "plans.yaml",
    system: "Policy administration",
    owner: "Product",
    reviewed: "2026-09-01",
  },
  wording: {
    file: "policy_wording.md",
    system: "Published policy documents",
    owner: "Legal",
    reviewed: "2026-09-01",
  },
  manual: {
    file: "claims_manual.md",
    system: "Claims operations",
    owner: "Head of claims operations",
    reviewed: "2026-08-15",
  },
};

function step(stepId: number, kind: Step["kind"], content: unknown): Step {
  return {
    step_id: stepId,
    kind,
    content: JSON.stringify(content),
    created_at: "2026-10-22T10:00:00+00:00",
  };
}

function lookup(
  stepId: number,
  what: string,
  sources: (typeof SOURCES)[keyof typeof SOURCES][],
) {
  return step(stepId, "lookup", { tool: "get_plan", what, sources });
}

async function panel(name: string) {
  const heading = await screen.findByRole("heading", { name, level: 2 });
  const found = heading.closest("section");
  if (!found) throw new Error("The heading is not in a panel");
  return within(found);
}

function stepItems() {
  return screen.getAllByRole("listitem").filter((item) => {
    return item.classList.contains("step");
  });
}

it("shows a tool call by the name the agent recorded, the Gateway's included", async () => {
  const call = {
    name: "undercover-context___get_plan",
    args: { plan: "first" },
  };
  stubApi(routes([step(1, "tool_call", call)]));
  renderClaim();
  const work = await panel("The agent's work");
  expect(work.getByText("undercover-context___get_plan")).toBeDefined();
});

it("shows a lookup with what was looked up and the file and system", async () => {
  stubApi(
    routes([
      lookup(1, "the economy plan", [SOURCES.plans]),
      lookup(2, 'a search for "deductible"', [SOURCES.wording, SOURCES.manual]),
    ]),
  );
  renderClaim();
  await panel("The agent's work");
  const [plan, search] = stepItems();
  expect(plan.textContent).toContain("Looked up the economy plan");
  expect(plan.textContent).toContain("From plans.yaml (Policy administration)");
  expect(search.textContent).toContain(
    "From policy_wording.md (Published policy documents) and claims_manual.md (Claims operations)",
  );
});

it("shows a memory search with what it found, and a save with what it saved", async () => {
  const found = ["Travels to Rome often.", "A delayed flight in 2025, paid."];
  const saved = {
    claim: { summary: "A lost bag", claim_type: "baggage" },
    decision: {
      decision: "approve",
      payout: 420,
      section: "5",
      reason: "Lost.",
    },
  };
  stubApi(
    routes([
      step(1, "memory_search", { query: "earlier delays", found }),
      step(2, "memory_search", { query: "lost bags", found: [] }),
      step(3, "memory_save", saved),
    ]),
  );
  renderClaim();
  await panel("The agent's work");
  const [first, second, third] = stepItems();
  expect(first.textContent).toContain('Searched memory for "earlier delays"');
  expect(within(first).getAllByRole("listitem")).toHaveLength(2);
  expect(first.textContent).toContain("A delayed flight in 2025, paid.");
  expect(second.textContent).toContain("Nothing remembered.");
  expect(third.textContent).toContain("Saved to memory");
  expect(third.textContent).toContain('"summary": "A lost bag"');
  expect(third.textContent).toContain('"reason": "Lost."');
});

it("shows a handler's send back with their note", async () => {
  const note = "The Meridian Air refund was already paid.";
  stubApi(routes([step(1, "sent_back", { note, by: "Dana Whitfield" })]));
  renderClaim();
  await panel("The agent's work");
  const [sentBack] = stepItems();
  expect(
    within(sentBack).getByText("Sent back by Dana Whitfield"),
  ).toBeDefined();
  expect(within(sentBack).getByText(note)).toBeDefined();
});

const ON_FILE =
  "Claims manual section 14: an approval needs its calculation on file.";
const NO_REASON = "Claims manual section 14: a decision record needs a reason";
const DENIED = "The Gateway refused the call: Tool Execution Denied";

it.each([
  ["the app's", false, JSON.stringify({ detail: ON_FILE }), "Refused", ON_FILE],
  [
    "the request check's",
    false,
    JSON.stringify({ detail: [{ type: "section_14", msg: NO_REASON }] }),
    "Refused",
    NO_REASON,
  ],
  ["the Gateway's", true, DENIED, "Refused by the Gateway", DENIED],
])(
  "shows %s refusal standing out",
  async (_, gateway, reason, label, shown) => {
    const refused = { tool: "record_decision", reason, gateway };
    stubApi(routes([step(1, "refusal", refused)]));
    renderClaim();
    await panel("The agent's work");
    const [refusal] = stepItems();
    expect(refusal.classList.contains("step-refusal")).toBe(true);
    expect(within(refusal).getByText(label).className).toBe("step-flagged");
    expect(within(refusal).getByText("record_decision")).toBeDefined();
    expect(within(refusal).getByText(shown)).toBeDefined();
  },
);

it("lists each lookup once in Context used, by file with its source", async () => {
  stubApi(
    routes([
      lookup(1, "the economy plan", [SOURCES.plans]),
      lookup(2, 'a search for "deductible"', [SOURCES.wording, SOURCES.manual]),
      lookup(3, "section 5 of the policy wording", [SOURCES.wording]),
      lookup(4, "the economy plan", [SOURCES.plans]),
      step(5, "tool_result", { name: "get_claim", content: "{}" }),
    ]),
  );
  renderClaim();
  const used = await panel("Context used");
  const files = used.getAllByRole("heading", { level: 3 });
  expect(files.map((file) => file.textContent)).toEqual([
    "plans.yaml",
    "policy_wording.md",
    "claims_manual.md",
  ]);
  expect(
    used.getByText(
      "Policy administration, kept by Product, reviewed Sep 1, 2026",
    ),
  ).toBeDefined();
  expect(
    used.getByText(
      "Claims operations, kept by Head of claims operations, reviewed Aug 15, 2026",
    ),
  ).toBeDefined();
  expect(used.getAllByRole("listitem").map((item) => item.textContent)).toEqual(
    [
      "the economy plan",
      'a search for "deductible"',
      "section 5 of the policy wording",
      'a search for "deductible"',
    ],
  );
});

it("says when nothing was looked up in the context layer yet", async () => {
  stubApi(routes([], "waiting"));
  renderClaim();
  const used = await panel("Context used");
  expect(used.getByText("Nothing looked up yet.")).toBeDefined();
});
