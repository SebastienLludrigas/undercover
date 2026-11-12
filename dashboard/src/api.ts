export type Status =
  | "waiting"
  | "in_progress"
  | "waiting_for_sign_off"
  | "decided"
  | "left_for_handler";

export type DecisionKind = "approve" | "decline" | "refer";

export interface QueueRow {
  claim_id: string;
  customer_name: string;
  claim_type: string;
  summary: string;
  amount_claimed: number;
  submitted_on: string;
  status: Status;
  decision: DecisionKind | null;
  payout: number | null;
}

export interface Item {
  description: string;
  category: string;
  amount: number;
}

export interface ClaimDocument {
  name: string;
  type: string;
  content: string;
}

export interface Decision {
  decision: DecisionKind;
  payout: number;
  section: string;
  reason: string;
  decided_at: string;
  signed_off_by: string | null;
  signed_off_at: string | null;
}

export interface Payment {
  amount: number;
  paid_at: string;
  signed_off_by: string | null;
  signed_off_at: string | null;
}

export interface Claim {
  claim_id: string;
  policy_id: string;
  customer_id: string;
  claim_type: string;
  submitted_on: string;
  incident_date: string;
  incident_location: string;
  summary: string;
  story: string;
  items: Item[];
  amount_claimed: number;
  documents: ClaimDocument[];
  status: Status;
  thread_id: string | null;
  run_id: string | null;
  attempts: number;
  copy_of: string | null;
  decision: Decision | null;
  payment: Payment | null;
}

export interface Policy {
  policy_id: string;
  plan: string;
  add_ons: string[];
  purchased_on: string;
  sold_through: string;
  trip: {
    destination: string;
    departs_on: string;
    returns_on: string;
    trip_cost: number;
  };
  travelers: string[];
}

export interface PreviousClaim {
  claim_id: string;
  filed_on: string;
  claim_type: string;
  summary: string;
  outcome: string;
  amount_paid: number;
}

export interface ClaimHistory {
  customer_id: string;
  name: string;
  customer_since: string;
  previous_claims: PreviousClaim[];
}

export interface Handler {
  handler_id: string;
  name: string;
  role: string;
}

export interface Step {
  step_id: number;
  kind: "tool_call" | "tool_result" | "message" | "error";
  content: string;
  created_at: string;
}

export type RunStatus = "running" | "finished" | "stopped";

export type EvalSet = "evaluation" | "held_out";

/** One of a run's claims: where it stands, and its time and model cost in the run. */
export interface RunClaim {
  claim_id: string;
  status: Status;
  decision: DecisionKind | null;
  payout: number | null;
  started_at: string | null;
  seconds: number;
  cost: number;
}

/** Where a finished dispatch left its claims, built from our records. */
export interface Summary {
  approved: number;
  declined: number;
  referred: number;
  waiting_for_sign_off: { claim_id: string; payout: number }[];
  left_for_handler: string[];
  unfinished: string[];
}

export interface Run {
  run_id: string;
  kind: "dispatch" | "evaluation";
  n: number;
  model: string;
  reasoning_effort: string;
  status: RunStatus;
  started_at: string;
  finished_at: string | null;
  summary: Summary | null;
  claims: RunClaim[];
  cost: number;
  seconds: number | null;
}

/** The lab's measures of an evaluation. */
export interface Scores {
  decision_accuracy: number;
  accuracy: number;
  cost_of_mistakes: number;
  straight_through: number;
  cost_per_claim: number;
  seconds_per_claim: number;
  seconds: number | null;
}

/** An evaluation as the scoreboard lists it, with its scores. */
export interface Evaluation {
  run_id: string;
  kind: "evaluation";
  n: number;
  model: string;
  reasoning_effort: string;
  eval_set: EvalSet;
  tiny: boolean;
  status: RunStatus;
  started_at: string;
  finished_at: string | null;
  cost: number;
  seconds: number | null;
  scores: Scores;
}

/** An evaluation's copy, with the agent's answer beside the handler's. */
export interface ScoredClaim extends RunClaim {
  copy_of: string;
  handler_decision: DecisionKind;
  handler_payout: number;
  right: boolean;
  mistake_cost: number;
}

/** An evaluation with each of its copies scored. */
export interface EvaluationDetail extends Evaluation {
  claims: ScoredClaim[];
}

const API = "/api";

/** The paths of the backend's operations that the dashboard reads. */
export const paths = {
  claims: "/claims",
  claim: (claimId: string) => `/claims/${claimId}`,
  steps: (claimId: string) => `/claims/${claimId}/steps`,
  policy: (policyId: string) => `/policies/${policyId}`,
  claimHistory: (customerId: string) => `/customers/${customerId}/claims`,
  handlers: "/handlers",
  latestDispatch: "/dispatches/latest",
  evaluations: "/evaluations",
  evaluation: (runId: string) => `/evaluations/${runId}`,
  instructions: "/instructions",
};

export class NotFound extends Error {}

/** Send a request to one of the backend's write operations; the error carries the
 * backend's message. */
async function post<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const { detail } = (await response.json()) as { detail: string };
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

/** Run a write and give back why it failed, or "" when it succeeds: the reducer of
 * a form's Action, whose state is the failure. */
export async function failure(
  _: unknown,
  write: () => Promise<unknown>,
): Promise<string> {
  try {
    await write();
    return "";
  } catch (reason: unknown) {
    return reason instanceof Error ? reason.message : String(reason);
  }
}

/** Sign off a held payout as a handler. */
export function signOff(claimId: string, handlerId: string): Promise<Claim> {
  return post(`/claims/${claimId}/sign-off`, { handler_id: handlerId });
}

/** Ask for a dispatch with n claim agents at once. */
export function startDispatch(n: number): Promise<{ run_id: string }> {
  return post("/dispatches", { n });
}

/** Ask for an evaluation of a set, all of it or its tiny claims, with n claim
 * agents at once. */
export function startEvaluation(
  n: number,
  evalSet: EvalSet,
  tiny: boolean,
): Promise<{ run_id: string }> {
  return post("/evaluations", { n, eval_set: evalSet, tiny });
}

/** Fetch one resource from the backend's API. */
export async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${API}${path}`);
  if (response.status === 404) throw new NotFound(path);
  if (!response.ok)
    throw new Error(`${path} returned ${String(response.status)}`);
  return (await response.json()) as T;
}
