import { paths, type Run } from "./api";
import { Pending, TodoBadge } from "./components";
import { moment } from "./format";
import { useResource } from "./useResource";

function RunView({ run }: Readonly<{ run: Run }>) {
  return (
    <>
      <p className="muted">
        Started {moment(run.started_at)}, at most {run.cap}{" "}
        {run.cap === 1 ? "claim" : "claims"}
        {run.finished_at && `, finished ${moment(run.finished_at)}`}
      </p>
      {run.todos.length === 0 && <p className="muted">No to-do items yet.</p>}
      <ol className="todos">
        {run.todos.map((todo) => (
          <li key={todo.content} className="todo">
            <TodoBadge status={todo.status} />
            <span>{todo.content}</span>
          </li>
        ))}
      </ol>
      {run.summary && <p className="run-summary">{run.summary}</p>}
    </>
  );
}

/** The latest run of the agent: its to-do list as it goes, then its summary. */
export function RunPanel() {
  const run = useResource<Run | null>(paths.latestRun, true);
  return (
    <section className="panel run" aria-label="Current run">
      <h2>Current run</h2>
      {run.state !== "loaded" && <Pending resource={run} />}
      {run.state === "loaded" &&
        (run.data ? (
          <RunView run={run.data} />
        ) : (
          <p className="muted">No runs yet.</p>
        ))}
    </section>
  );
}
