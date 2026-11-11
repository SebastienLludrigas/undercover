import type { DecisionKind, EvalSet, RunStatus, Status } from "./api";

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

/** Turn a code such as trip_delay into a label such as Trip delay. */
export function label(code: string): string {
  const words = code.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export const STATUSES: Record<Status, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  waiting_for_sign_off: "Waiting for sign-off",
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
