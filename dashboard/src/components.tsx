import { useLayoutEffect, useRef, type ReactNode } from "react";
import type {
  ConfigurationVersion,
  DecisionKind,
  ProposalStatus,
  RoundStage,
  RunStatus,
  Status,
} from "./api";
import {
  DECISIONS,
  PROPOSAL_STATUSES,
  ROUND_STAGES,
  RUN_STATUSES,
  STATUSES,
  VERSION_STATUSES,
} from "./format";
import type { Resource } from "./useResource";

/** The top of a page: its title and a line on what the page is for. */
export function PageHeader({
  title,
  children,
}: Readonly<{ title: ReactNode; children: ReactNode }>) {
  return (
    <div className="page-header">
      <h1>{title}</h1>
      <p className="lede">{children}</p>
    </div>
  );
}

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

/** A version's status: Current for the version in use, or kept, being tried or
 * rolled back. */
export function VersionBadge({
  version,
}: Readonly<{ version: Pick<ConfigurationVersion, "status" | "current"> }>) {
  if (version.current) {
    return <span className="badge version-current">Current</span>;
  }
  return (
    <span className={`badge version-${version.status}`}>
      {VERSION_STATUSES[version.status]}
    </span>
  );
}

/** Where a round has got to. */
export function RoundBadge({ stage }: Readonly<{ stage: RoundStage }>) {
  return <span className={`badge stage-${stage}`}>{ROUND_STAGES[stage]}</span>;
}

/** Whether a handler has decided a proposal yet, and how. */
export function ProposalBadge({
  status,
}: Readonly<{ status: ProposalStatus }>) {
  return (
    <span className={`badge proposal-${status}`}>
      {PROPOSAL_STATUSES[status]}
    </span>
  );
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

/** The loader's route: an arc of the circle of radius 90 around (80, 100), from
 * 50 degrees left of its top to 50 degrees right. */
const ROUTE = "M 11.06 42.15 A 90 90 0 0 1 148.94 42.15";

/**
 * A flight along a route, in the middle of the screen while a page loads. Its
 * animations keep the time of the page's load rather than their own, so a loader
 * that takes over from another as the load goes on carries on the same flight.
 */
export function Loader() {
  const loader = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const animations = loader.current?.getAnimations({ subtree: true }) ?? [];
    for (const animation of animations) animation.startTime = 0;
  }, []);
  return (
    <div ref={loader} className="loader" role="status" aria-label="Loading">
      <svg width="200" height="70" viewBox="0 0 160 56" aria-hidden="true">
        <path className="loader-route" d={ROUTE} pathLength={100} />
        <path className="loader-flown" d={ROUTE} pathLength={100} />
        <circle className="loader-stop" cx="11.06" cy="42.15" r="3.5" />
        <circle className="loader-stop" cx="148.94" cy="42.15" r="3.5" />
        <circle className="loader-plane" cx="80" cy="10" r="5" />
      </svg>
    </div>
  );
}

/** What to show while a resource is not loaded yet, or could not be. */
export function Pending<T>({ resource }: Readonly<{ resource: Resource<T> }>) {
  if (resource.state === "failed") {
    return (
      <p className="notice">
        The backend could not be reached. Check that it is running, then reload
        the page.
      </p>
    );
  }
  if (resource.state === "missing") {
    return <p className="notice">Not found.</p>;
  }
  if (resource.state === "refused") {
    return <p className="notice">{resource.reason}</p>;
  }
  return <Loader />;
}
