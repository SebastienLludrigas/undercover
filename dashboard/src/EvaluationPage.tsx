import { Link, useParams } from "react-router";
import {
  paths,
  type DecisionKind,
  type EvaluationDetail,
  type ScoredClaim,
  type Scores,
} from "./api";
import {
  DecisionBadge,
  PageHeader,
  Pending,
  RunStatusBadge,
} from "./components";
import {
  EVAL_SETS,
  check,
  cost,
  duration,
  grade,
  money,
  percent,
} from "./format";
import { useResource } from "./useResource";

function Measures({ scores }: Readonly<{ scores: Scores }>) {
  const measures: [string, string][] = [
    ["Decision accuracy", percent(scores.decision_accuracy)],
    ["Accuracy", percent(scores.accuracy)],
    ["Grade", scores.grade === null ? "Not graded" : grade(scores.grade)],
    ["Cost of mistakes", money(scores.cost_of_mistakes)],
    ["Straight through", percent(scores.straight_through)],
    ["Cost per claim", cost(scores.cost_per_claim)],
    ["Judge cost", cost(scores.judge_cost)],
    ["Time per claim", duration(scores.seconds_per_claim)],
  ];
  if (scores.seconds !== null)
    measures.push(["Time", duration(scores.seconds)]);
  return (
    <ul className="counts scores" aria-label="Scores">
      {measures.map(([name, value]) => (
        <li key={name} className="panel count">
          <span>{name}</span>
          <span className="mono count-number">{value}</span>
        </li>
      ))}
    </ul>
  );
}

function Answer({
  decision,
  payout,
}: Readonly<{ decision: DecisionKind | null; payout: number | null }>) {
  if (decision === null) return <span className="muted">No decision</span>;
  return (
    <span className="answer">
      <DecisionBadge decision={decision} />
      <span className="mono">{money(payout ?? 0)}</span>
    </span>
  );
}

/** The judge's grade on a claim, with its two checks, or Not graded. */
function Graded({ claim }: Readonly<{ claim: ScoredClaim }>) {
  if (claim.grade === null || claim.letter === null) {
    return (
      <>
        <td className="muted">Not graded</td>
        <td className="muted">—</td>
        <td className="muted">—</td>
      </>
    );
  }
  return (
    <>
      <td className="nowrap">
        <span className={`badge grade-${claim.letter}`}>{claim.letter}</span>{" "}
        <span className="mono">{grade(claim.grade)}</span>
      </td>
      <td>{check(claim.same_grounds ?? 0)}</td>
      <td>{check(claim.same_section ?? 0)}</td>
    </>
  );
}

function Row({ claim }: Readonly<{ claim: ScoredClaim }>) {
  return (
    <tr className={claim.right ? "" : "miss"}>
      <td className="mono">
        <Link to={`/claims/${claim.claim_id}`}>{claim.claim_id}</Link>
      </td>
      <td className="mono">{claim.copy_of}</td>
      <td>
        <Answer
          decision={claim.handler_decision}
          payout={claim.handler_payout}
        />
      </td>
      <td>
        <Answer decision={claim.decision} payout={claim.payout} />
      </td>
      <td>
        <span className={claim.right ? "badge right" : "badge wrong"}>
          {claim.right ? "Right" : "Miss"}
        </span>
      </td>
      <Graded claim={claim} />
      <td className="mono amount">{money(claim.mistake_cost)}</td>
      <td className="mono amount">{cost(claim.cost)}</td>
      <td className="mono amount">{duration(claim.seconds)}</td>
    </tr>
  );
}

function EvaluationView({
  evaluation,
}: Readonly<{ evaluation: EvaluationDetail }>) {
  return (
    <>
      <PageHeader
        title={
          <>
            Evaluation <RunStatusBadge status={evaluation.status} />
          </>
        }
      >
        {EVAL_SETS[evaluation.eval_set]}
        {evaluation.tiny && ", its five tiny claims"}, with {evaluation.n} at
        once on <span className="mono">{evaluation.model}</span> (
        {evaluation.reasoning_effort})
      </PageHeader>
      {evaluation.stop_reason && (
        <p className="muted">{evaluation.stop_reason}</p>
      )}
      <Measures scores={evaluation.scores} />
      <div className="panel table-panel">
        <table aria-label="Claims">
          <thead>
            <tr>
              <th>Claim</th>
              <th>Copy of</th>
              <th>Handler</th>
              <th>Agent</th>
              <th>Result</th>
              <th>Grade</th>
              <th>Same grounds</th>
              <th>Same section</th>
              <th className="amount">Mistake cost</th>
              <th className="amount">Model cost</th>
              <th className="amount">Time</th>
            </tr>
          </thead>
          <tbody>
            {evaluation.claims.map((claim) => (
              <Row key={claim.claim_id} claim={claim} />
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/** One evaluation: its measures, and each claim beside the handler's decision. */
export function EvaluationPage() {
  const { runId = "" } = useParams();
  const evaluation = useResource<EvaluationDetail>(
    paths.evaluation(runId),
    true,
  );
  if (evaluation.state === "missing") {
    return (
      <PageHeader title="Evaluation not found">
        There's no evaluation {runId}.{" "}
        <Link to="/scoreboard">Back to the scoreboard</Link>
      </PageHeader>
    );
  }
  if (evaluation.state !== "loaded") return <Pending resource={evaluation} />;
  return <EvaluationView evaluation={evaluation.data} />;
}
