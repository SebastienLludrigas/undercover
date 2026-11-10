import type { DecisionKind, RunStatus, Status } from "./api";
import { DECISIONS, RUN_STATUSES, STATUSES } from "./format";
import type { Resource } from "./useResource";

export function StatusBadge({ status }: Readonly<{ status: Status }>) {
  return <span className={`badge status-${status}`}>{STATUSES[status]}</span>;
}

export function DecisionBadge({
  decision,
}: Readonly<{ decision: DecisionKind }>) {
  return (
    <span className={`badge decision-${decision}`}>{DECISIONS[decision]}</span>
  );
}

export function RunStatusBadge({ status }: Readonly<{ status: RunStatus }>) {
  return <span className={`badge run-${status}`}>{RUN_STATUSES[status]}</span>;
}

/** The number of claim agents a run works with at once, 1 to 25. */
export function ClaimAgentsField({
  value,
  onChange,
}: Readonly<{ value: string; onChange: (value: string) => void }>) {
  return (
    <>
      <label htmlFor="claim-agents">Claim agents at once</label>
      <input
        id="claim-agents"
        type="number"
        min={1}
        max={25}
        required
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      />
    </>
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
