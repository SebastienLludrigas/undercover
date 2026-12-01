import type {
  CalledContent,
  CopilotStep,
  ResultContent,
  Turn,
} from "./copilotTypes";
import { because } from "./format";

/** A tool call with its result once it has run, its step, and when it was
 * asked for. */
export interface Card {
  called: CalledContent;
  stepId: number;
  askedAt: string;
  result?: ResultContent;
}

/** Each tool call of a turn with its result, in the order they were asked for. */
export function cards(steps: CopilotStep[]): Card[] {
  const found: Card[] = [];
  for (const step of steps) {
    if (step.kind === "tool_call") {
      found.push({
        called: step.content,
        stepId: step.step_id,
        askedAt: step.created_at,
      });
    } else {
      const card = found.find(
        ({ called }) => called.call_id === step.content.call_id,
      );
      if (card) card.result = step.content;
    }
  }
  return found;
}

/** A turn's cards before its confirmation card's pause and after it, the
 * `sign_off_claim` card among those after, since the Copilot records it once the
 * handler has answered. A turn with no card has them all before. */
export function aroundPause(turn: Turn): { before: Card[]; after: Card[] } {
  const all = cards(turn.steps);
  const last = turn.confirmation?.after_step ?? Infinity;
  return {
    before: all.filter(({ stepId }) => stepId <= last),
    after: all.filter(({ stepId }) => stepId > last),
  };
}

/** What came of an answered card, read from the `sign_off_claim` card after
 * the pause: "Signed off and paid" only once that card is done, never from the
 * answer alone or from a sign-off refused before the pause. */
export function outcome(turn: Turn): string {
  if (turn.confirmation_answer === "cancel") {
    const why = turn.canceled_because;
    return why
      ? `Canceled: ${why.charAt(0).toLowerCase()}${why.slice(1)}`
      : "Canceled";
  }
  const card = aroundPause(turn).after.find(
    ({ called }) => called.tool === "sign_off_claim",
  );
  if (!card) return "You chose to sign off and pay";
  if (!card.result) {
    return turn.status === "working"
      ? "Signing off"
      : "The sign-off didn't finish. The claim's page shows where it stands.";
  }
  if (card.result.status === "refused") return because(card.result.content);
  return "Signed off and paid";
}
