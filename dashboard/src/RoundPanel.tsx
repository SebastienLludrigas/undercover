import { useState } from "react";
import {
  decideProposal,
  stopRound,
  type Proposal,
  type Round,
  type Scores,
} from "./api";
import { ProposalBadge, RoundBadge } from "./components";
import { ConfirmedAction } from "./ConfirmDialog";
import { BeforeAfter, DiffView } from "./DiffView";
import { cost, duration, grade, money, moment, percent } from "./format";

const STEPS = [
  "First evaluations",
  "Change",
  "Evaluations",
  "Verdict",
  "Recipe",
  "Finished",
];

/** The step an open round is on. */
function currentStep(round: Round): number {
  switch (round.stage) {
    case "first_evaluations":
      return 0;
    case "waiting_for_change":
      return 1;
    case "evaluating":
      return 2;
    case "waiting_for_recipe":
      return 4;
    case "improving":
      if (round.verdict) return 4;
      return round.version === null ? 1 : 2;
    default:
      return 5;
  }
}

function stepState(index: number, current: number) {
  if (index < current) return "done";
  return index === current ? "current" : "next";
}

function Steps({ round }: Readonly<{ round: Round }>) {
  const current = currentStep(round);
  const progress = round.progress;
  return (
    <ol className="stepper" aria-label="Where the round has got to">
      {STEPS.map((name, index) => {
        const state = stepState(index, current);
        return (
          <li
            key={name}
            className={state}
            aria-current={state === "current" ? "step" : undefined}
          >
            <span className="step-name">{name}</span>
            {state === "current" && progress && (
              <span className="step-detail">
                {`${String(progress.started)} of ${String(progress.of)}`}
              </span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/** What the round is doing now, in a sentence. */
function now(round: Round): string {
  const started = round.progress
    ? `${String(round.progress.started)} of ${String(round.progress.of)} started`
    : "";
  const version = String(round.version);
  switch (round.stage) {
    case "first_evaluations":
      return `Running the current version's first evaluations: ${started}.`;
    case "improving":
      if (round.verdict) return "The improver is working on a new recipe.";
      if (round.version !== null)
        return `Version ${version} is approved: the improver is about to evaluate it.`;
      return "The improver is working on a change.";
    case "waiting_for_change":
      return "A change waits for a handler's approval.";
    case "evaluating":
      return `Evaluating version ${version}: ${started}.`;
    case "waiting_for_recipe":
      return "A new recipe waits for a handler's approval.";
    case "finished":
      return round.version === null
        ? "Finished with no version tried."
        : "Finished.";
    case "stopped":
      return `Stopped by ${round.stopped_by ?? "a handler"}.`;
  }
}

const MEASURES: [string, (scores: Scores) => string][] = [
  ["Accuracy", (s) => percent(s.accuracy)],
  ["Grade", (s) => (s.grade === null ? "Not graded" : grade(s.grade))],
  ["Cost per claim", (s) => cost(s.cost_per_claim)],
  ["Time per claim", (s) => duration(s.seconds_per_claim)],
];

function Verdict({ round }: Readonly<{ round: Round }>) {
  const said = round.verdict === "kept" ? "kept" : "rolled back";
  const shown = (scores: Scores | null, measure: (s: Scores) => string) =>
    scores ? measure(scores) : "—";
  return (
    <section className="verdict" aria-labelledby="verdict">
      <h3 id="verdict">Verdict</h3>
      <p>{`Version ${String(round.version)} ${said}: ${round.why ?? ""}.`}</p>
      <table className="compact">
        <thead>
          <tr>
            <th>Held-out</th>
            <th className="amount">Before</th>
            <th className="amount">After</th>
          </tr>
        </thead>
        <tbody>
          {MEASURES.map(([name, measure]) => (
            <tr key={name}>
              <th scope="row">{name}</th>
              <td className="mono amount">
                {shown(round.held_out_before, measure)}
              </td>
              <td className="mono amount">
                {shown(round.held_out_after, measure)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Decide({
  proposal,
  allowed,
}: Readonly<{ proposal: Proposal; allowed: boolean }>) {
  const [reason, setReason] = useState("");
  const what = proposal.kind;
  const next =
    proposal.kind === "change"
      ? "The improver then evaluates the new version once on the evaluation set and twice on the held-out set, and the rule keeps it or rolls it back."
      : "The next round follows the new recipe.";
  return (
    <div className="decide">
      <label htmlFor="rejection">Reason for rejecting</label>
      <textarea
        id="rejection"
        rows={2}
        value={reason}
        disabled={!allowed}
        placeholder="Write why, to reject it"
        onChange={(event) => {
          setReason(event.target.value);
        }}
      />
      <div className="form-actions">
        <ConfirmedAction
          label="Approve"
          title={`Approve this ${what}?`}
          confirm="Approve"
          className="primary"
          disabled={!allowed}
          action={() => decideProposal(proposal, "approve", "")}
        >
          <p>{next}</p>
          <p className="muted">Your approval is recorded with your name.</p>
        </ConfirmedAction>
        <ConfirmedAction
          label="Reject"
          title={`Reject this ${what}?`}
          confirm="Reject"
          className="secondary"
          disabled={!allowed || reason.trim() === ""}
          action={() => decideProposal(proposal, "reject", reason.trim())}
        >
          <p>The improver gets your reason: {reason.trim()}</p>
        </ConfirmedAction>
      </div>
    </div>
  );
}

function ProposalPanel({
  proposal,
  allowed,
}: Readonly<{ proposal: Proposal; allowed: boolean }>) {
  const heading =
    proposal.kind === "change" ? "Proposed change" : "Proposed recipe";
  return (
    <section className="proposal" aria-labelledby="proposal">
      <h3 id="proposal">{heading}</h3>
      <dl className="fact-groups">
        {proposal.kind === "change" && (
          <>
            <BeforeAfter label="Model" values={proposal.change.model} />
            <BeforeAfter
              label="Reasoning effort"
              values={proposal.change.reasoning_effort}
            />
          </>
        )}
        <div>
          <dt>Reason</dt>
          <dd>{proposal.reason}</dd>
        </div>
      </dl>
      <h4>
        {proposal.kind === "change"
          ? `Instructions, from version ${String(proposal.change.from_version)}`
          : `Recipe, from version ${String(proposal.change.from_version)}`}
      </h4>
      <DiffView
        diff={
          proposal.kind === "change"
            ? proposal.change.instructions
            : proposal.change.recipe
        }
      />
      <Decide proposal={proposal} allowed={allowed} />
    </section>
  );
}

function Proposals({ proposals }: Readonly<{ proposals: Proposal[] }>) {
  return (
    <table className="compact" aria-label="Proposals">
      <thead>
        <tr>
          <th>Proposal</th>
          <th>Reason</th>
          <th>Status</th>
          <th>Decided</th>
          <th>Handler's reason</th>
        </tr>
      </thead>
      <tbody>
        {proposals.map((proposal) => (
          <tr key={proposal.proposal_id}>
            <td className="nowrap">
              {proposal.kind === "change" ? "Change" : "Recipe"}
            </td>
            <td>{proposal.reason}</td>
            <td>
              <ProposalBadge status={proposal.status} />
            </td>
            <td>
              {proposal.decided_by && proposal.decided_at ? (
                <>
                  {proposal.decided_by}
                  <br />
                  <span className="muted nowrap">
                    {moment(proposal.decided_at)}
                  </span>
                </>
              ) : (
                <span className="muted">Not yet</span>
              )}
            </td>
            <td>{proposal.rejection}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The latest round: where it has got to, the proposal waiting for a handler,
 * its verdict, and a way to stop it while it is open. */
export function RoundPanel({
  round,
  allowed,
}: Readonly<{ round: Round; allowed: boolean }>) {
  const open = round.status === "open";
  const waiting = round.proposals.find((p) => p.status === "waiting");
  const limit = money(round.settings.round_spending_limit);
  return (
    <section className="panel round" aria-labelledby="round">
      <div className="round-heading">
        <h2 id="round">Round {round.round_no}</h2>
        <RoundBadge stage={round.stage} />
        {open && (
          <ConfirmedAction
            label="Stop the round"
            title={`Stop round ${String(round.round_no)}?`}
            confirm="Stop the round"
            className="secondary"
            disabled={!allowed}
            action={() => stopRound(round.round_id)}
          >
            <p>
              Its work in hand finishes and nothing more starts. A version it is
              trying without a verdict yet is rolled back.
            </p>
          </ConfirmedAction>
        )}
      </div>
      <dl className="fact-groups">
        <div>
          <dt>Started</dt>
          <dd>
            {round.started_by}, {moment(round.started_at)}
          </dd>
        </div>
        <div>
          <dt>Recipe</dt>
          <dd>Version {round.recipe_version}</dd>
        </div>
        <div>
          <dt>Spent</dt>
          <dd className="mono nowrap">
            {cost(round.cost)} of {limit}
          </dd>
        </div>
      </dl>
      {open && <Steps round={round} />}
      <p className="round-now">{now(round)}</p>
      {open && waiting && (
        <ProposalPanel proposal={waiting} allowed={allowed} />
      )}
      {round.verdict && <Verdict round={round} />}
      {round.proposals.length > 0 && <Proposals proposals={round.proposals} />}
    </section>
  );
}
