import {
  startTransition,
  useActionState,
  useState,
  type SubmitEvent,
} from "react";
import { Link } from "react-router";
import {
  failure,
  startDispatch,
  type Run,
  type RunClaim,
  type Summary,
} from "./api";
import {
  ClaimAgentsField,
  DecisionBadge,
  Pending,
  RunStatusBadge,
  StatusBadge,
} from "./components";
import { cost, duration, listing, moment, money } from "./format";
import type { Resource } from "./useResource";

/** Write a dispatch's summary in sentences, leaving out what is empty. */
function sentences(summary: Summary): string[] {
  const counts = [
    `${String(summary.approved)} approved`,
    `${String(summary.declined)} declined`,
    `${String(summary.referred)} referred`,
  ];
  const held = summary.waiting_for_sign_off.map(
    (claim) => `${claim.claim_id} for ${money(claim.payout)}`,
  );
  const parts: [string, string[]][] = [
    ["Waiting for a sign-off", held],
    ["Left for a handler", summary.left_for_handler],
    ["Not finished, for the next dispatch", summary.unfinished],
  ];
  return [
    `${listing(counts)}.`,
    ...parts
      .filter(([, claims]) => claims.length > 0)
      .map(([label, claims]) => `${label}: ${listing(claims)}.`),
  ];
}

function ClaimLine({ claim }: Readonly<{ claim: RunClaim }>) {
  return (
    <li className="run-claim">
      <Link className="mono" to={`/claims/${claim.claim_id}`}>
        {claim.claim_id}
      </Link>
      <span>
        <StatusBadge status={claim.status} />
      </span>
      <span>
        {claim.decision && <DecisionBadge decision={claim.decision} />}
      </span>
      <span className="mono amount">
        {claim.payout !== null && money(claim.payout)}
      </span>
    </li>
  );
}

/** Start a dispatch with the claim agents the handler sets; the app creates it
 * and hands it over to the agent, and the latest dispatch shows it. */
function StartForm() {
  const [n, setN] = useState("3");
  const [error, send, sending] = useActionState(failure, "");

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    startTransition(() => {
      send(() => startDispatch(Number(n)));
    });
  };

  return (
    <form className="start-form" onSubmit={submit}>
      <ClaimAgentsField value={n} onChange={setN} />
      <button type="submit" disabled={sending}>
        Start
      </button>
      {error && !sending && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </form>
  );
}

function RunView({ run }: Readonly<{ run: Run }>) {
  return (
    <>
      <ul className="run-facts" aria-label="About the dispatch">
        <li>
          <RunStatusBadge status={run.status} />
        </li>
        <li>
          {run.n === 1 ? "1 claim agent" : `${String(run.n)} claim agents`} at
          once
        </li>
        <li>
          Model cost <span className="mono">{cost(run.cost)}</span>
        </li>
        {run.seconds !== null && (
          <li>
            Took <span className="mono">{duration(run.seconds)}</span>
          </li>
        )}
      </ul>
      <p className="muted">
        Started {moment(run.started_at)}
        {run.finished_at && `, finished ${moment(run.finished_at)}`}
      </p>
      {run.stop_reason && <p className="muted">{run.stop_reason}</p>}
      {run.claims.length === 0 && <p className="muted">No claims to work.</p>}
      <ol className="run-claims" aria-label="Dispatched claims">
        {run.claims.map((claim) => (
          <ClaimLine key={claim.claim_id} claim={claim} />
        ))}
      </ol>
      {run.summary && (
        <ul className="run-summary" aria-label="Summary">
          {sentences(run.summary).map((sentence) => (
            <li key={sentence}>{sentence}</li>
          ))}
        </ul>
      )}
    </>
  );
}

/** The latest dispatch: its claims as they are worked, then its summary. */
export function RunPanel({ run }: Readonly<{ run: Resource<Run | null> }>) {
  return (
    <section className="panel run" aria-label="Latest dispatch">
      <h2>Latest dispatch</h2>
      <StartForm />
      {run.state !== "loaded" && <Pending resource={run} />}
      {run.state === "loaded" &&
        (run.data ? (
          <RunView run={run.data} />
        ) : (
          <p className="muted">No dispatches yet.</p>
        ))}
    </section>
  );
}
