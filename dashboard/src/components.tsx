import type { DecisionKind, Status, TodoStatus } from "./api";
import { DECISIONS, STATUSES, TODO_STATUSES } from "./format";
import type { Resource } from "./useResource";

export function StatusBadge({ status }: Readonly<{ status: Status }>) {
  return <span className={`badge status-${status}`}>{STATUSES[status]}</span>;
}

export function TodoBadge({ status }: Readonly<{ status: TodoStatus }>) {
  return (
    <span className={`badge todo-${status}`}>{TODO_STATUSES[status]}</span>
  );
}

export function DecisionBadge({
  decision,
}: Readonly<{ decision: DecisionKind }>) {
  return (
    <span className={`badge decision-${decision}`}>{DECISIONS[decision]}</span>
  );
}

/** What to show while a resource is not loaded yet, or could not be. */
export function Pending<T>({ resource }: Readonly<{ resource: Resource<T> }>) {
  if (resource.state === "failed") {
    return <p className="notice">The backend could not be reached.</p>;
  }
  if (resource.state === "missing") {
    return <p className="notice">Not found.</p>;
  }
  return <p className="notice">Loading…</p>;
}
