import type { AuthChangeEvent, Session } from "@supabase/supabase-js";
import { act } from "@testing-library/react";
import { vi } from "vitest";
import type {
  ChangeProposal,
  Claim,
  ClaimHistory,
  ConfigurationVersion,
  Handler,
  Policy,
  QueueRow,
  RecipeProposal,
  RecipeVersion,
  Round,
  Scores,
  Settings,
} from "./api";
import { supabase } from "./auth";

export const DANA: Handler = {
  handler_id: "HND-01",
  name: "Dana Whitfield",
  role: "Senior Claims Handler",
  email: "dana.whitfield@undercover.example",
  can_approve_over_limit: true,
};

export const MARCUS: Handler = {
  handler_id: "HND-02",
  name: "Marcus Oyelaran",
  role: "Claims Handler",
  email: "marcus.oyelaran@undercover.example",
  can_approve_over_limit: false,
};

type AuthCallback = (event: AuthChangeEvent, session: Session | null) => void;

/**
 * Stub the Supabase client: a handler signed in with an access token that
 * expires in an hour, or in the seconds given, or nobody with null. Signing out
 * calls back as Supabase does.
 */
export function stubSession(
  token: string | null = "dana-token",
  secondsLeft = 3600,
) {
  const expiresAt = Math.floor(Date.now() / 1000) + secondsLeft;
  const session = token
    ? ({ access_token: token, expires_at: expiresAt } as Session)
    : null;
  const callbacks: AuthCallback[] = [];
  vi.spyOn(supabase.auth, "onAuthStateChange").mockImplementation(
    (callback) => {
      callbacks.push((event, changed) => {
        void callback(event, changed);
      });
      void callback("INITIAL_SESSION", session);
      const subscription = {
        id: "test",
        callback: () => undefined,
        unsubscribe: vi.fn(),
      };
      return { data: { subscription } };
    },
  );
  vi.spyOn(supabase.auth, "getSession").mockResolvedValue(
    session
      ? { data: { session }, error: null }
      : { data: { session: null }, error: null },
  );
  const signOut = vi.spyOn(supabase.auth, "signOut").mockImplementation(() => {
    for (const callback of callbacks) callback("SIGNED_OUT", null);
    return Promise.resolve({ error: null });
  });
  const signIn = vi.spyOn(supabase.auth, "signInWithPassword");
  return { signIn, signOut };
}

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
  copy_of: null,
  decision: null,
  sent_back_decisions: [],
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

export const SETTINGS: Settings = {
  values: {
    payout_approval_limit: 1000,
    objectives: { accuracy: 0.6, grade: 1 },
    noise: {
      accuracy: 0.1,
      grade: 0.15,
      cost_per_claim: 0.15,
      seconds_per_claim: 0.15,
    },
    tolerance: {
      accuracy: 0.1,
      grade: 0.15,
      cost_per_claim: 1,
      seconds_per_claim: 0.25,
    },
    round_spending_limit: 0.5,
    round_claim_agents: 25,
  },
  changes: [],
  models_allowed: {
    "openai/gpt-6-luna": {
      reasoning_efforts: ["none", "low", "medium"],
      price_per_million_tokens: { input: 0.1, output: 0.5 },
    },
  },
};

export const HELD_OUT: Scores = {
  decision_accuracy: 0.72,
  accuracy: 0.64,
  cost_of_mistakes: 4500,
  straight_through: 0.88,
  cost_per_claim: 0.002,
  seconds_per_claim: 12,
  seconds: 300,
  grade: 1.8,
  judge_cost: 0.0025,
};

export const VERSION_1: ConfigurationVersion = {
  version: 1,
  instructions: "Decide the claim from the sections you read.",
  model: "openai/gpt-6-luna",
  reasoning_effort: "low",
  reason: "The claim agent as it stood before the improver",
  proposed_by: "UnderCover",
  approved_by: "UnderCover",
  approved_at: "2026-11-16T10:00:00+00:00",
  based_on: null,
  round_id: null,
  status: "kept",
  why: null,
  current: true,
  change: null,
  scores: { evaluation: { ...HELD_OUT, accuracy: 0.8 }, held_out: HELD_OUT },
};

export const VERSION_2: ConfigurationVersion = {
  ...VERSION_1,
  version: 2,
  instructions:
    "Decide the claim from the sections you read.\nCheck the dates.",
  reasoning_effort: "medium",
  reason: "Most misses approved claims filed too late.",
  proposed_by: "The improver",
  approved_by: "Dana Whitfield",
  based_on: 1,
  status: "rolled_back",
  why: "no score improved by more than the noise",
  current: false,
  change: {
    from_version: 1,
    instructions: [
      [
        {
          kind: "unchanged",
          text: "Decide the claim from the sections you read.",
        },
        { kind: "added", text: "Check the dates." },
      ],
    ],
    model: ["openai/gpt-6-luna", "openai/gpt-6-luna"],
    reasoning_effort: ["low", "medium"],
  },
  scores: {
    evaluation: HELD_OUT,
    held_out: { ...HELD_OUT, accuracy: 0.68, grade: 1.9 },
  },
};

export const RECIPE_1: RecipeVersion = {
  version: 1,
  recipe: "1. Call read_results.\n2. Propose a change.",
  reason: "The lab's first recipe",
  proposed_by: "UnderCover",
  approved_by: "UnderCover",
  approved_at: "2026-11-16T10:00:00+00:00",
  round_id: null,
  change: null,
};

export const RECIPE_2: RecipeVersion = {
  ...RECIPE_1,
  version: 2,
  recipe: "1. Call read_results.\n2. Propose one rule at a time.",
  reason: "One rule per claim fixed one claim only.",
  proposed_by: "The improver",
  approved_by: "Dana Whitfield",
  round_id: "round-1",
  change: {
    from_version: 1,
    recipe: [
      [
        { kind: "unchanged", text: "1. Call read_results." },
        { kind: "removed", text: "2. Propose a change." },
        { kind: "added", text: "2. Propose one rule at a time." },
      ],
    ],
  },
};

export const CHANGE_PROPOSAL: ChangeProposal = {
  proposal_id: 1,
  round_id: "round-1",
  kind: "change",
  content: {
    instructions: VERSION_2.instructions,
    model: VERSION_2.model,
    reasoning_effort: VERSION_2.reasoning_effort,
  },
  reason: VERSION_2.reason,
  based_on: 1,
  status: "waiting",
  decided_by: null,
  decided_at: null,
  rejection: null,
  change: {
    from_version: 1,
    instructions: [
      [
        {
          kind: "unchanged",
          text: "Decide the claim from the sections you read.",
        },
        { kind: "added", text: "Check the dates." },
      ],
    ],
    model: ["openai/gpt-6-luna", "openai/gpt-6-luna"],
    reasoning_effort: ["low", "medium"],
  },
};

export const RECIPE_PROPOSAL: RecipeProposal = {
  proposal_id: 2,
  round_id: "round-1",
  kind: "recipe",
  content: { recipe: RECIPE_2.recipe },
  reason: RECIPE_2.reason,
  based_on: 1,
  status: "waiting",
  decided_by: null,
  decided_at: null,
  rejection: null,
  change: {
    from_version: 1,
    recipe: [
      [
        { kind: "unchanged", text: "1. Call read_results." },
        { kind: "removed", text: "2. Propose a change." },
        { kind: "added", text: "2. Propose one rule at a time." },
      ],
    ],
  },
};

const APPROVED = {
  status: "approved",
  decided_by: "Dana Whitfield",
  decided_at: "2026-11-16T10:20:00+00:00",
} as const;

/** Round 1 in its first evaluations. */
export const ROUND: Round = {
  round_no: 1,
  round_id: "round-1",
  status: "open",
  stage: "first_evaluations",
  recipe_version: 1,
  settings: SETTINGS.values,
  version: null,
  reason: null,
  held_out_before: null,
  held_out_after: null,
  verdict: null,
  why: null,
  started_by: "Dana Whitfield",
  started_at: "2026-11-16T10:00:00+00:00",
  finished_at: null,
  stopped_by: null,
  stop_reason: null,
  progress: { started: 2, of: 3 },
  proposals: [],
  cost: 0.1234,
};

/** Round 1 at each stage it goes through. */
export const ROUNDS: Record<string, Round> = {
  firstEvaluations: ROUND,
  improving: { ...ROUND, stage: "improving", progress: null },
  changeWaiting: {
    ...ROUND,
    stage: "waiting_for_change",
    progress: null,
    proposals: [CHANGE_PROPOSAL],
  },
  evaluating: {
    ...ROUND,
    stage: "evaluating",
    version: 2,
    reason: VERSION_2.reason,
    progress: { started: 1, of: 3 },
    proposals: [{ ...CHANGE_PROPOSAL, ...APPROVED }],
  },
  verdict: {
    ...ROUND,
    stage: "improving",
    version: 2,
    reason: VERSION_2.reason,
    progress: null,
    held_out_before: HELD_OUT,
    held_out_after: { ...HELD_OUT, accuracy: 0.8, grade: 2.1 },
    verdict: "kept",
    why: "accuracy improved",
    proposals: [{ ...CHANGE_PROPOSAL, ...APPROVED }],
  },
  recipeWaiting: {
    ...ROUND,
    stage: "waiting_for_recipe",
    version: 2,
    progress: null,
    held_out_before: HELD_OUT,
    held_out_after: { ...HELD_OUT, accuracy: 0.8, grade: 2.1 },
    verdict: "kept",
    why: "accuracy improved",
    proposals: [{ ...CHANGE_PROPOSAL, ...APPROVED }, RECIPE_PROPOSAL],
  },
  finished: {
    ...ROUND,
    status: "finished",
    stage: "finished",
    version: 2,
    progress: null,
    held_out_before: HELD_OUT,
    held_out_after: { ...HELD_OUT, accuracy: 0.8, grade: 2.1 },
    verdict: "kept",
    why: "accuracy improved",
    finished_at: "2026-11-16T10:40:00+00:00",
    proposals: [
      { ...CHANGE_PROPOSAL, ...APPROVED },
      { ...RECIPE_PROPOSAL, ...APPROVED },
    ],
  },
  stopped: {
    ...ROUND,
    status: "stopped",
    stage: "stopped",
    progress: null,
    stopped_by: "Dana Whitfield",
    stop_reason: "Stopped by Dana Whitfield",
    finished_at: "2026-11-16T10:05:00+00:00",
  },
};

export const ROUTES: Record<string, unknown> = {
  "/claims": QUEUE,
  "/claims/CLM-1002": CLAIM,
  "/policies/POL-2002": POLICY,
  "/customers/CUS-3002/claims": HISTORY,
  "/dispatches/latest": null,
  "/evaluations": [],
  "/handlers/me": DANA,
  "/configuration": [VERSION_1],
  "/settings": SETTINGS,
  "/rounds": [],
  "/recipes": [RECIPE_1],
  "/copilot/conversations": [],
};

/**
 * Stub fetch so that each API path returns its JSON, and anything else a 404.
 * Writes look up "<method> <path>", such as "POST /dispatches"; a Response value,
 * or a promise of one, is returned as it is.
 */
export function stubApi(routes: Record<string, unknown> = ROUTES) {
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    const path = url.replace(/^\/api/, "");
    const method = init?.method ?? "GET";
    const key = method === "GET" ? path : `${method} ${path}`;
    const value = routes[key];
    if (value instanceof Response) return Promise.resolve(value);
    if (value instanceof Promise) return value as Promise<Response>;
    return Promise.resolve(
      key in routes
        ? Response.json(value)
        : Response.json({ detail: "Not found" }, { status: 404 }),
    );
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

/** A response held back until the test answers it with its JSON. */
export function later() {
  let answer: (value: unknown) => void = () => undefined;
  const response = new Promise<Response>((resolve) => {
    answer = (value) => {
      resolve(Response.json(value));
    };
  });
  return { response, answer };
}

/** Let the stubbed fetch's answers reach the page. */
export function settle() {
  return act(() => new Promise((resolve) => setTimeout(resolve, 50)));
}

/** The first write the stubbed fetch gets, once it has one: a write waits for
 * the access token before it is sent. */
export function posted(fetch: ReturnType<typeof stubApi>, method = "POST") {
  return vi.waitFor(() => {
    const call = fetch.mock.calls.find(([, init]) => init?.method === method);
    if (!call) throw new Error(`No ${method} yet`);
    return call;
  });
}
