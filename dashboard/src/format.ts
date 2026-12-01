import type {
  DecisionKind,
  EvalSet,
  ProposalStatus,
  RoundStage,
  RunStatus,
  Status,
  VersionStatus,
} from "./api";

const dollars = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
});

const lists = new Intl.ListFormat("en-US", { type: "conjunction" });

/** Join words into a list, such as CLM-1001, CLM-1002, and CLM-1003. */
export function listing(words: string[]): string {
  return lists.format(words);
}

/** Format an amount in US dollars, such as $1,250.00. */
export function money(amount: number): string {
  return dollars.format(amount);
}

const costs = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 4,
  maximumFractionDigits: 4,
});

/** Format a model cost in US dollars to four decimal places, such as $0.0163. */
export function cost(amount: number): string {
  return costs.format(amount);
}

const shares = new Intl.NumberFormat("en-US", {
  style: "percent",
  maximumFractionDigits: 0,
});

/** Format a share as a percentage, such as 40%. */
export function percent(share: number): string {
  return shares.format(share);
}

/** Format seconds as a time, such as 41s or 2m 33s. */
export function duration(seconds: number): string {
  const whole = Math.round(seconds);
  const minutes = Math.floor(whole / 60);
  const rest = `${String(whole % 60)}s`;
  return minutes ? `${String(minutes)}m ${rest}` : rest;
}

const days = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeZone: "UTC",
});

/** Format an ISO date such as 2026-06-24 as Jun 24, 2026. */
export function date(iso: string): string {
  return days.format(new Date(iso));
}

const moments = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
});

/** Format an ISO timestamp in local time, such as Oct 26, 2026, 9:05 PM. */
export function moment(iso: string): string {
  return moments.format(new Date(iso));
}

/** Format the judge's grade from 0 to 3, such as 1.60. */
export function grade(value: number): string {
  return value.toFixed(2);
}

/** Show one of the judge's checks as Yes, from a probability of 0.5, or No. */
export function check(probability: number): string {
  return probability >= 0.5 ? "Yes" : "No";
}

/** Turn a code such as trip_delay into a label such as Trip delay. */
export function label(code: string): string {
  const words = code.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export const STATUSES: Record<Status, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  waiting_for_sign_off: "Waiting for sign-off",
  sent_back: "Sent back",
  decided: "Decided",
  left_for_handler: "Left for a handler",
};

export const DECISIONS: Record<DecisionKind, string> = {
  approve: "Approved",
  decline: "Declined",
  refer: "Referred",
};

export const RUN_STATUSES: Record<RunStatus, string> = {
  running: "Running",
  finished: "Finished",
  stopped: "Stopped",
};

export const EVAL_SETS: Record<EvalSet, string> = {
  evaluation: "Evaluation set",
  held_out: "Held-out set",
};

export const VERSION_STATUSES: Record<VersionStatus, string> = {
  kept: "Kept",
  trying: "Being tried",
  rolled_back: "Rolled back",
};

export const PROPOSAL_STATUSES: Record<ProposalStatus, string> = {
  waiting: "Waiting",
  approved: "Approved",
  rejected: "Rejected",
};

export const ROUND_STAGES: Record<RoundStage, string> = {
  first_evaluations: "First evaluations",
  improving: "Improver working",
  waiting_for_change: "Change waiting",
  evaluating: "Evaluating",
  waiting_for_recipe: "Recipe waiting",
  finished: "Finished",
  stopped: "Stopped",
};

/** Pretty-print the backend's JSON, or show the text as it is. */
export function pretty(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

/** The app's `detail` on a refusal: a sentence, or the request's errors. */
type Detail = string | { msg: string }[];

/** A refusal's reason in words: the app's `detail`, each of the request's errors
 * by its message, or else the text as it is. */
export function because(reason: string): string {
  try {
    const { detail } = JSON.parse(reason) as { detail?: Detail };
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map(({ msg }) => msg).join(" ");
    return reason;
  } catch {
    return reason;
  }
}
