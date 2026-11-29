import {
  startTransition,
  useActionState,
  useState,
  type SubmitEvent,
} from "react";
import { Link } from "react-router";
import {
  failure,
  paths,
  startEvaluation,
  type EvalSet,
  type Evaluation,
} from "./api";
import {
  ClaimAgentsField,
  PageHeader,
  Pending,
  RunStatusBadge,
} from "./components";
import {
  EVAL_SETS,
  cost,
  duration,
  grade,
  moment,
  money,
  percent,
} from "./format";
import { useResource } from "./useResource";

/** Start an evaluation of the set the handler picks, all of it or its five tiny
 * claims; the app creates it and hands it over to the agent, and the scoreboard
 * shows it. */
function StartForm() {
  const [evalSet, setEvalSet] = useState<EvalSet>("evaluation");
  const [tiny, setTiny] = useState(false);
  const [n, setN] = useState("3");
  const [error, send, sending] = useActionState(failure, "");

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    startTransition(() => {
      send(() => startEvaluation(Number(n), evalSet, tiny));
    });
  };

  return (
    <form className="start-form panel" onSubmit={submit}>
      <label htmlFor="eval-set">Set</label>
      <select
        id="eval-set"
        value={evalSet}
        onChange={(event) => {
          setEvalSet(event.target.value as EvalSet);
        }}
      >
        {Object.entries(EVAL_SETS).map(([value, name]) => (
          <option key={value} value={value}>
            {name}
          </option>
        ))}
      </select>
      <label className="check">
        <input
          type="checkbox"
          checked={tiny}
          onChange={(event) => {
            setTiny(event.target.checked);
          }}
        />
        Only its five tiny claims
      </label>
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

/** A moment that breaks, if it must, between its day and its time. */
function Moment({ iso }: Readonly<{ iso: string }>) {
  const shown = moment(iso);
  const at = shown.lastIndexOf(", ");
  return (
    <>
      <span className="nowrap">{shown.slice(0, at + 1)}</span>{" "}
      <span className="nowrap">{shown.slice(at + 2)}</span>
    </>
  );
}

function Row({ evaluation }: Readonly<{ evaluation: Evaluation }>) {
  const { scores } = evaluation;
  return (
    <tr>
      <td>
        <Link to={`/scoreboard/${evaluation.run_id}`}>
          <Moment iso={evaluation.started_at} />
        </Link>
      </td>
      <td className="nowrap">
        {EVAL_SETS[evaluation.eval_set]}
        {evaluation.tiny && ", tiny"}
      </td>
      <td className="mono amount">{evaluation.n}</td>
      <td>
        <span className="mono nowrap">{evaluation.model}</span>{" "}
        <span className="muted block">{evaluation.reasoning_effort}</span>
      </td>
      <td>
        <RunStatusBadge status={evaluation.status} />
      </td>
      <td className="mono amount">{percent(scores.decision_accuracy)}</td>
      <td className="mono amount">{percent(scores.accuracy)}</td>
      <td className="mono amount">
        {scores.grade === null ? (
          <span className="muted">Not graded</span>
        ) : (
          grade(scores.grade)
        )}
      </td>
      <td className="mono amount">{money(scores.cost_of_mistakes)}</td>
      <td className="mono amount">{percent(scores.straight_through)}</td>
      <td className="mono amount">{cost(scores.cost_per_claim)}</td>
      <td className="mono amount">{cost(scores.judge_cost)}</td>
      <td className="mono amount">{duration(scores.seconds_per_claim)}</td>
      <td className="mono amount">
        {scores.seconds === null ? "" : duration(scores.seconds)}
      </td>
    </tr>
  );
}

function Evaluations({ evaluations }: Readonly<{ evaluations: Evaluation[] }>) {
  if (evaluations.length === 0) {
    return <p className="muted">No evaluations yet.</p>;
  }
  return (
    <div className="panel table-panel">
      <table aria-label="Evaluations" className="dense">
        <thead>
          <tr>
            <th>Started</th>
            <th>Set</th>
            <th className="amount">N</th>
            <th>Model and effort</th>
            <th>Status</th>
            <th className="amount">Decision accuracy</th>
            <th className="amount">Accuracy</th>
            <th className="amount">Grade</th>
            <th className="amount">Cost of mistakes</th>
            <th className="amount">Straight through</th>
            <th className="amount">Cost per claim</th>
            <th className="amount">Judge cost</th>
            <th className="amount">Time per claim</th>
            <th className="amount">Time</th>
          </tr>
        </thead>
        <tbody>
          {evaluations.map((evaluation) => (
            <Row key={evaluation.run_id} evaluation={evaluation} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The evaluations, newest first, with every measure, and a form to start one. */
export function ScoreboardPage() {
  const evaluations = useResource<Evaluation[]>(paths.evaluations, true);
  return (
    <>
      <PageHeader title="Scoreboard">
        How the agent's decisions compare with our handlers' on a labelled set.
      </PageHeader>
      <StartForm />
      {evaluations.state === "loaded" ? (
        <Evaluations evaluations={evaluations.data} />
      ) : (
        <Pending resource={evaluations} />
      )}
    </>
  );
}
