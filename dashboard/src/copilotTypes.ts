import type { Source } from "./Steps";

/** One of the handler's earlier conversations, as the list shows it. */
export interface ConversationListed {
  conversation_id: string;
  title: string;
  started_at: string;
}

/** The icon a card shows for its tool. */
export type ToolKind =
  "claims" | "customers" | "context" | "work" | "memory" | "action";

/** A tool call as the Copilot records it when the model asks for a tool. */
export interface CalledContent {
  call_id: string;
  tool: string;
  kind: ToolKind;
  input: string;
  args: Record<string, unknown>;
}

/** A tool call's result once it has run, its content trimmed to 2,000
 * characters, with a context-layer answer's files. */
export interface ResultContent {
  call_id: string;
  status: "done" | "refused";
  content: string;
  sources: Source[];
  seconds: number;
}

export type CopilotStep =
  | {
      step_id: number;
      kind: "tool_call";
      content: CalledContent;
      created_at: string;
    }
  | {
      step_id: number;
      kind: "tool_result";
      content: ResultContent;
      created_at: string;
    };

/** A turn's status as the app reads it: a turn working for more than 20
 * minutes reads as stopped. */
export type TurnStatus = "working" | "waiting" | "done" | "failed" | "stopped";

/** The card for a claim held for a sign-off, from our records. */
/** A confirmation card, with the turn's last step before its pause, or 0. */
export interface Confirmation {
  claim_id: string;
  customer_name: string;
  payout: number;
  reason: string;
  after_step: number;
}

export type ConfirmationAnswer = "sign_off" | "cancel";

export interface Turn {
  turn_id: number;
  message: string;
  status: TurnStatus;
  started_at: string;
  answer: string | null;
  model_calls: number;
  cost: number;
  seconds: number;
  confirmation: Confirmation | null;
  confirmation_answer: ConfirmationAnswer | null;
  canceled_because: string | null;
  error: string | null;
  steps: CopilotStep[];
}

export interface Conversation extends ConversationListed {
  turns: Turn[];
}

/** A message's turn, as the app answers once it has handed it over. */
export interface TurnStarted {
  conversation_id: string;
  turn_id: number;
}
