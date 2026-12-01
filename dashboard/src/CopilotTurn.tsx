import { ConfirmationCard } from "./ConfirmationCard";
import type { Turn } from "./copilotTypes";
import { cost } from "./format";
import { Markdown } from "./Markdown";
import { aroundPause, type Card } from "./copilotSteps";
import { StepCard } from "./StepCard";

/** The small print under an answer: its model calls, their cost and the
 * Copilot's working time. */
function SmallPrint({ turn }: Readonly<{ turn: Turn }>) {
  const calls =
    turn.model_calls === 1
      ? "1 model call"
      : `${String(turn.model_calls)} model calls`;
  const seconds = Math.round(turn.seconds);
  return (
    <p className="small-print">
      {calls}, <span className="mono">{cost(turn.cost)}</span>,{" "}
      {String(seconds)} {seconds === 1 ? "second" : "seconds"}
    </p>
  );
}

function Cards({
  shown,
  turn,
  now,
}: Readonly<{ shown: Card[]; turn: Turn; now: number }>) {
  return shown.map((card) => (
    <StepCard
      key={card.called.call_id}
      card={card}
      turnStatus={turn.status}
      now={now}
    />
  ));
}

/** How a turn that didn't end with an answer ended. */
function Ended({ turn }: Readonly<{ turn: Turn }>) {
  if (turn.status === "failed") {
    return <p className="error">The Copilot couldn't finish: {turn.error}</p>;
  }
  return (
    <p className="error">
      This turn stopped before it finished. Please ask again.
    </p>
  );
}

/** One turn of a conversation: the handler's message on the right, the
 * Copilot's cards as they come, with its confirmation card where it paused if it
 * asked for one, and its answer on the left once done. */
export function CopilotTurn({
  turn,
  now,
  onAnswered,
}: Readonly<{ turn: Turn; now: number; onAnswered: () => void }>) {
  const { before, after } = aroundPause(turn);
  return (
    <div className="copilot-turn">
      <p className="said">{turn.message}</p>
      <Cards shown={before} turn={turn} now={now} />
      {turn.confirmation && (
        <ConfirmationCard
          turn={turn}
          card={turn.confirmation}
          onAnswered={onAnswered}
        />
      )}
      <Cards shown={after} turn={turn} now={now} />
      {turn.status === "working" && (
        <p className="working">
          <span className="spinner" aria-hidden="true" />
          Working
        </p>
      )}
      {turn.status === "done" && (
        <div className="copilot-answer">
          <Markdown text={turn.answer ?? ""} />
          <SmallPrint turn={turn} />
        </div>
      )}
      {(turn.status === "failed" || turn.status === "stopped") && (
        <Ended turn={turn} />
      )}
    </div>
  );
}
