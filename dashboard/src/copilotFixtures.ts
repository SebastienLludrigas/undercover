import type {
  CalledContent,
  Conversation,
  CopilotStep,
  ResultContent,
  Turn,
} from "./copilotTypes";

export const CONVERSATION_ID = "5d8a3b0e-7c41-4d6f-9a2e-1b3c4d5e6f70";

const ASKED_AT = "2026-12-01T10:00:00+00:00";

let steps = 0;

/** A tool call's step, asked for at 10:00:00. */
export function called(content: Partial<CalledContent> = {}): CopilotStep {
  steps += 1;
  return {
    step_id: steps,
    kind: "tool_call",
    content: {
      call_id: "call-1",
      tool: "get_claim",
      kind: "claims",
      input: "CLM-1012",
      args: { claim_id: "CLM-1012" },
      ...content,
    },
    created_at: ASKED_AT,
  };
}

/** A tool call's result, done in 0.4 seconds. */
export function result(content: Partial<ResultContent> = {}): CopilotStep {
  steps += 1;
  return {
    step_id: steps,
    kind: "tool_result",
    content: {
      call_id: "call-1",
      status: "done",
      content: '{"claim_id": "CLM-1012"}',
      sources: [],
      seconds: 0.4,
      ...content,
    },
    created_at: ASKED_AT,
  };
}

/** A turn of Dana's, done with a short answer, with any changes. */
export function turn(changes: Partial<Turn> = {}): Turn {
  return {
    turn_id: 1,
    message: "What's on my plate?",
    status: "done",
    started_at: ASKED_AT,
    answer: "Nothing waits for you.",
    model_calls: 2,
    cost: 0.0042,
    seconds: 3.2,
    confirmation: null,
    confirmation_answer: null,
    canceled_because: null,
    error: null,
    steps: [],
    ...changes,
  };
}

/** The card for CLM-1013, held for a sign-off. */
export const CARD = {
  claim_id: "CLM-1013",
  customer_name: "Stuart Price",
  payout: 1350,
  reason: "Covered under section 4.2 for a delayed bag.",
  after_step: 0,
};

/** A turn waiting on the card for CLM-1013. */
export const WAITING = turn({
  turn_id: 2,
  message: "Sign off CLM-1013",
  status: "waiting",
  answer: null,
  confirmation: CARD,
});

/** A conversation of Dana's with its turns. */
export function conversation(turns: Turn[]): Conversation {
  return {
    conversation_id: CONVERSATION_ID,
    title: turns[0]?.message ?? "",
    started_at: ASKED_AT,
    turns,
  };
}

/** The conversation's read, for the stubbed API. */
export const READ = `/copilot/conversations/${CONVERSATION_ID}`;
