import type { Card } from "./copilotSteps";
import type { TurnStatus } from "./copilotTypes";
import { KindIcon } from "./icons";
import { because, pretty } from "./format";

function seconds(value: number): string {
  return `${value.toFixed(1)} s`;
}

/** Where a card stands: from its result, or else from its turn. A card still
 * working shows the seconds since it was asked for, as of the turn's last read. */
function CardState({
  card,
  turnStatus,
  now,
}: Readonly<{ card: Card; turnStatus: TurnStatus; now: number }>) {
  const { result } = card;
  if (result?.status === "done") {
    return (
      <span className="card-state">Done in {seconds(result.seconds)}</span>
    );
  }
  if (result) {
    return (
      <span className="card-state refused">
        Refused: {because(result.content)}
      </span>
    );
  }
  if (turnStatus === "working") {
    const since = Math.max(0, (now - Date.parse(card.askedAt)) / 1000);
    return (
      <span className="card-state">
        <span className="spinner" aria-hidden="true" />
        Working, {seconds(since)}
      </span>
    );
  }
  return (
    <span className="card-state refused">
      {turnStatus === "stopped" ? "Stopped" : "Failed"} with its turn
    </span>
  );
}

/** A card for one of the Copilot's tool calls: its kind's icon, the tool and
 * its main input, and where it stands; opened, what was asked, what came back
 * and the files a context answer came from. */
export function StepCard({
  card,
  turnStatus,
  now,
}: Readonly<{ card: Card; turnStatus: TurnStatus; now: number }>) {
  const { called, result } = card;
  const action = called.kind === "action" ? " action" : "";
  return (
    <details className={`copilot-card${action}`}>
      <summary>
        <KindIcon kind={called.kind} />
        <span className="mono">{called.tool}</span>
        {called.input && <span className="card-input">{called.input}</span>}
        <CardState card={card} turnStatus={turnStatus} now={now} />
      </summary>
      <p className="card-label">Asked</p>
      <pre>{JSON.stringify(called.args, null, 2)}</pre>
      {result && (
        <>
          <p className="card-label">Came back</p>
          <pre>{pretty(result.content)}</pre>
          {result.sources.length > 0 && (
            <ul className="card-sources">
              {result.sources.map((source) => (
                <li key={source.file}>
                  <span className="mono">{source.file}</span>, kept by{" "}
                  {source.owner}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </details>
  );
}
