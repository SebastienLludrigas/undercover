import { vi } from "vitest";
import type { Claim, ClaimHistory, Policy, QueueRow } from "./api";

export const QUEUE: QueueRow[] = [
  {
    claim_id: "CLM-1001",
    customer_name: "Maya Patel",
    claim_type: "trip_delay",
    summary: "Flight home canceled",
    amount_claimed: 420,
    submitted_on: "2026-06-24",
    status: "decided",
    decision: "approve",
    payout: 420,
  },
  {
    claim_id: "CLM-1002",
    customer_name: "Tom Reyes",
    claim_type: "baggage",
    summary: "Suitcase lost",
    amount_claimed: 1150,
    submitted_on: "2026-07-02",
    status: "waiting",
    decision: null,
    payout: null,
  },
];

export const CLAIM: Claim = {
  claim_id: "CLM-1002",
  policy_id: "POL-2002",
  customer_id: "CUS-3002",
  claim_type: "baggage",
  submitted_on: "2026-07-02",
  incident_date: "2026-06-28",
  incident_location: "Lisbon, Portugal",
  summary: "Suitcase lost",
  story: "The airline lost my suitcase on the way to Lisbon.",
  items: [
    { description: "Suitcase", category: "luggage", amount: 400 },
    { description: "Jacket", category: "clothing", amount: 750 },
  ],
  amount_claimed: 1150,
  documents: [
    {
      name: "Airline report",
      type: "carrier_report",
      content: "Bag not delivered.",
    },
  ],
  status: "waiting",
  thread_id: null,
  run_id: null,
  attempts: 0,
  decision: null,
  payment: null,
};

export const POLICY: Policy = {
  policy_id: "POL-2002",
  plan: "premium",
  add_ons: ["electronics_plus"],
  purchased_on: "2026-05-01",
  sold_through: "UnderCover website",
  trip: {
    destination: "Lisbon, Portugal",
    departs_on: "2026-06-27",
    returns_on: "2026-07-05",
    trip_cost: 2400,
  },
  travelers: ["Tom Reyes", "Ana Reyes"],
};

export const HISTORY: ClaimHistory = {
  customer_id: "CUS-3002",
  name: "Tom Reyes",
  customer_since: "2022-01-10",
  previous_claims: [
    {
      claim_id: "CLM-0300",
      filed_on: "2025-03-01",
      claim_type: "trip_delay",
      summary: "Train delayed overnight",
      outcome: "approved",
      amount_paid: 180,
    },
  ],
};

export const ROUTES: Record<string, unknown> = {
  "/claims": QUEUE,
  "/claims/CLM-1002": CLAIM,
  "/policies/POL-2002": POLICY,
  "/customers/CUS-3002/claims": HISTORY,
  "/runs/latest": null,
  "/instructions": {
    queue: "Plan the run, then hand each claim to work_claim.",
    claim: "Decide the claim from the sections you read.",
  },
};

/**
 * Stub fetch so that each API path returns its JSON, and anything else a 404.
 * POST requests look up "POST <path>"; a Response value is returned as it is.
 */
export function stubApi(routes: Record<string, unknown> = ROUTES) {
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    const path = url.replace(/^\/api/, "");
    const key = init?.method === "POST" ? `POST ${path}` : path;
    const value = routes[key];
    if (value instanceof Response) return Promise.resolve(value);
    return Promise.resolve(
      key in routes
        ? Response.json(value)
        : Response.json({ detail: "Not found" }, { status: 404 }),
    );
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
