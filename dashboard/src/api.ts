export type Status =
  | "waiting"
  | "in_progress"
  | "waiting_for_sign_off"
  | "sent_back"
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

/** One line of a payout's calculation. */
export interface CalculationLine {
  step: string;
  amount: number;
}

/** The calculation an approval rests on, line by line. */
export interface Calculation {
  lines: CalculationLine[];
  payout: number;
}

export interface Decision {
  decision: DecisionKind;
  payout: number;
  section: string;
  reason: string;
  approval_limit: number;
  calculation: Calculation | null;
  decided_by: string;
  decided_at: string;
  manual_version: string;
  signed_off_by: string | null;
  signed_off_at: string | null;
}

/** A decision a senior handler sent back to the agent, with their note. */
export interface SentBackDecision extends Omit<
  Decision,
  "signed_off_by" | "signed_off_at"
> {
  note: string;
  sent_back_by: string;
  sent_back_at: string;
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
  sent_back_decisions: SentBackDecision[];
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
  email: string;
  can_approve_over_limit: boolean;
}

export interface Step {
  step_id: number;
  kind:
    | "screening"
    | "tool_call"
    | "tool_result"
    | "lookup"
    | "memory_search"
    | "memory_save"
    | "refusal"
    | "message"
    | "sent_back"
    | "error";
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
  version: number;
  status: RunStatus;
  /** Why the run stopped, a sentence to show as it is. */
  stop_reason: string | null;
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
  /** The judge's average grade on the graded claims, from 0 (F) to 3 (A). */
  grade: number | null;
  judge_cost: number;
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
  /** Why the evaluation stopped, a sentence to show as it is. */
  stop_reason: string | null;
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
  grade: number | null;
  letter: Letter | null;
  /** The judge's probability that the agent gave the handler's grounds. */
  same_grounds: number | null;
  /** The judge's probability that the agent named the handler's section. */
  same_section: number | null;
  judge_cost: number | null;
}

export type Letter = "F" | "C" | "B" | "A";

/** An evaluation with each of its copies scored. */
export interface EvaluationDetail extends Evaluation {
  claims: ScoredClaim[];
}

import { accessToken, renewedAccessToken } from "./auth";
import type { ConfirmationAnswer, TurnStarted } from "./copilotTypes";

export interface DiffLine {
  kind: "added" | "removed" | "unchanged";
  text: string;
}

/** The lines that changed between two texts, in hunks with their context. */
export type Diff = DiffLine[][];

/** What a version changed from the version it was built on. */
export interface Change {
  from_version: number;
  instructions: Diff;
  model: [string, string];
  reasoning_effort: [string, string];
}

export type VersionStatus = "kept" | "trying" | "rolled_back";

/** One version of the claim agent's configuration. */
export interface ConfigurationVersion {
  version: number;
  instructions: string;
  model: string;
  reasoning_effort: string;
  reason: string;
  proposed_by: string;
  approved_by: string;
  approved_at: string;
  based_on: number | null;
  round_id: string | null;
  status: VersionStatus;
  why: string | null;
  current: boolean;
  change: Change | null;
  /** The averages of the evaluations rounds ran on it, on each set, or none yet. */
  scores: Record<EvalSet, Scores | null>;
}

/** What a recipe changed from the version before it. */
export interface RecipeChange {
  from_version: number;
  recipe: Diff;
}

/** One version of the improver's recipe. */
export interface RecipeVersion {
  version: number;
  recipe: string;
  reason: string;
  proposed_by: string;
  approved_by: string;
  approved_at: string;
  round_id: string | null;
  change: RecipeChange | null;
}

export type ProposalStatus = "waiting" | "approved" | "rejected";

interface ProposalRecord {
  proposal_id: number;
  round_id: string;
  reason: string;
  based_on: number;
  status: ProposalStatus;
  decided_by: string | null;
  decided_at: string | null;
  rejection: string | null;
}

/** A new version of the claim agent's configuration the improver proposes. */
export interface ChangeProposal extends ProposalRecord {
  kind: "change";
  content: { instructions: string; model: string; reasoning_effort: string };
  change: Change;
}

/** A new version of the recipe the improver proposes. */
export interface RecipeProposal extends ProposalRecord {
  kind: "recipe";
  content: { recipe: string };
  change: RecipeChange;
}

export type Proposal = ChangeProposal | RecipeProposal;

export type RoundStatus = "open" | "finished" | "stopped";

export type RoundStage =
  | "first_evaluations"
  | "improving"
  | "waiting_for_change"
  | "evaluating"
  | "waiting_for_recipe"
  | "finished"
  | "stopped";

/** A round of improvement, with where it has got to and what it has spent. */
export interface Round {
  round_no: number;
  round_id: string;
  status: RoundStatus;
  stage: RoundStage;
  recipe_version: number;
  /** The settings as they stood when the round started. */
  settings: SettingValues;
  /** The version the round tries, once a change is approved. */
  version: number | null;
  reason: string | null;
  held_out_before: Scores | null;
  held_out_after: Scores | null;
  verdict: VersionStatus | null;
  why: string | null;
  started_by: string;
  started_at: string;
  finished_at: string | null;
  stopped_by: string | null;
  /** Why the round stopped, a sentence to show as it is. */
  stop_reason: string | null;
  /** How many of the evaluations it is running have started. */
  progress: { started: number; of: number } | null;
  proposals: Proposal[];
  cost: number;
}

/** A value for each measure a new version is compared on. */
export interface Measures {
  accuracy: number;
  grade: number;
  cost_per_claim: number;
  seconds_per_claim: number;
}

/** Every setting a handler who can sign off over the limit may change. */
export interface SettingValues {
  payout_approval_limit: number;
  objectives: { accuracy: number; grade: number };
  noise: Measures;
  tolerance: Measures;
  round_spending_limit: number;
  round_claim_agents: number;
}

export interface SettingChange {
  change_id: number;
  key: keyof SettingValues;
  value: SettingValues[keyof SettingValues];
  changed_by: string;
  changed_at: string;
}

export interface ModelAllowed {
  reasoning_efforts: string[];
  price_per_million_tokens: { input: number; output: number };
}

export interface Settings {
  values: SettingValues;
  changes: SettingChange[];
  models_allowed: Record<string, ModelAllowed>;
}

const API = "/api";

/** The paths of the backend's operations that the dashboard reads. */
export const paths = {
  claims: "/claims",
  claim: (claimId: string) => `/claims/${claimId}`,
  steps: (claimId: string) => `/claims/${claimId}/steps`,
  policy: (policyId: string) => `/policies/${policyId}`,
  claimHistory: (customerId: string) => `/customers/${customerId}/claims`,
  signedInHandler: "/handlers/me",
  latestDispatch: "/dispatches/latest",
  evaluations: "/evaluations",
  evaluation: (runId: string) => `/evaluations/${runId}`,
  configuration: "/configuration",
  settings: "/settings",
  rounds: "/rounds",
  recipes: "/recipes",
  conversations: "/copilot/conversations",
  conversation: (conversationId: string) =>
    `/copilot/conversations/${conversationId}`,
};

export class NotFound extends Error {}

/** The backend's refusal of the signed-in handler, with its reason as the message. */
export class Unauthorized extends Error {}

/** The signed-in handler's access token as a header, for the backend to check. */
async function authorization(
  signIn: () => Promise<string | undefined> = accessToken,
): Promise<Record<string, string>> {
  const token = await signIn();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** Send a request to one of the backend's write operations, with a body or none
 * and the sign-in given; the error carries the backend's message. */
async function write<T>(
  method: "POST" | "PUT",
  path: string,
  body?: unknown,
  signIn: () => Promise<string | undefined> = accessToken,
): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(await authorization(signIn)),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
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

/** Sign off a held payout as the signed-in handler. */
export function signOff(claimId: string): Promise<Claim> {
  return write("POST", `/claims/${claimId}/sign-off`);
}

/** Send a held approval back to the agent with a note, as the signed-in handler. */
export function sendBack(claimId: string, note: string): Promise<Claim> {
  return write("POST", `/claims/${claimId}/send-back`, { note });
}

/** Ask for a dispatch with n claim agents at once. */
export function startDispatch(n: number): Promise<{ run_id: string }> {
  return write("POST", "/dispatches", { n });
}

/** Ask for an evaluation of a set, all of it or its tiny claims, with n claim
 * agents at once. */
export function startEvaluation(
  n: number,
  evalSet: EvalSet,
  tiny: boolean,
): Promise<{ run_id: string }> {
  return write("POST", "/evaluations", { n, eval_set: evalSet, tiny });
}

/** Ask for a round of improvement as the signed-in handler. */
export function startRound(): Promise<{ round_id: string }> {
  return write("POST", "/rounds");
}

/** Stop an open round as the signed-in handler. */
export function stopRound(roundId: string): Promise<Round> {
  return write("POST", `/rounds/${roundId}/stop`);
}

/** Approve or reject a proposal as the signed-in handler, with a reason for a
 * rejection. */
export function decideProposal(
  proposal: Proposal,
  decision: "approve" | "reject",
  reason: string,
): Promise<{ round_id: string }> {
  const path = `/rounds/${proposal.round_id}/proposals/${String(proposal.proposal_id)}`;
  return write("POST", `${path}/decision`, { decision, reason });
}

/** Change the settings as the signed-in handler. */
export function changeSettings(values: SettingValues): Promise<Settings> {
  return write("PUT", "/settings", values);
}

/** Start a conversation with the Copilot with a first message. The Copilot
 * works with the sign-in, so it's renewed first when it's about to expire. */
export function startConversation(message: string): Promise<TurnStarted> {
  return write("POST", paths.conversations, { message }, renewedAccessToken);
}

/** Send the next message in a conversation, with the sign-in renewed. */
export function sendMessage(
  conversationId: string,
  message: string,
): Promise<TurnStarted> {
  const path = `${paths.conversation(conversationId)}/turns`;
  return write("POST", path, { message }, renewedAccessToken);
}

/** Answer a turn's confirmation card, with the sign-in renewed. */
export function answerConfirmation(
  turnId: number,
  answer: ConfirmationAnswer,
): Promise<{ turn_id: number; answer: ConfirmationAnswer; changed: boolean }> {
  const path = `/copilot/turns/${String(turnId)}/answer`;
  return write("POST", path, { answer }, renewedAccessToken);
}

/** Fetch one resource from the backend's API. */
export async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    headers: await authorization(),
  });
  if (response.status === 404) throw new NotFound(path);
  if (response.status === 401) {
    const { detail } = (await response.json()) as { detail: string };
    throw new Unauthorized(detail);
  }
  if (!response.ok)
    throw new Error(`${path} returned ${String(response.status)}`);
  return (await response.json()) as T;
}
