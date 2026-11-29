import { Link } from "react-router";
import { paths, type QueueRow, type Run, type Status } from "./api";
import { DecisionBadge, PageHeader, Pending, StatusBadge } from "./components";
import { date, label, money } from "./format";
import { RunPanel } from "./RunPanel";
import { stillLoading, useResource, type Resource } from "./useResource";

const ORDER: Status[] = [
  "waiting",
  "in_progress",
  "waiting_for_sign_off",
  "sent_back",
  "decided",
  "left_for_handler",
];

function Counts({ claims }: Readonly<{ claims: QueueRow[] }>) {
  return (
    <ul className="counts" aria-label="Claims by status">
      {ORDER.map((status) => (
        <li key={status} className="panel count">
          <StatusBadge status={status} />
          <span className="mono count-number">
            {claims.filter((claim) => claim.status === status).length}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Row({ claim }: Readonly<{ claim: QueueRow }>) {
  return (
    <tr>
      <td className="mono">
        <Link to={`/claims/${claim.claim_id}`}>{claim.claim_id}</Link>
      </td>
      <td className="nowrap">{claim.customer_name}</td>
      <td>{label(claim.claim_type)}</td>
      <td className="summary">{claim.summary}</td>
      <td className="mono amount">{money(claim.amount_claimed)}</td>
      <td className="nowrap">{date(claim.submitted_on)}</td>
      <td>
        <StatusBadge status={claim.status} />
      </td>
      <td>{claim.decision && <DecisionBadge decision={claim.decision} />}</td>
      <td className="mono amount">
        {claim.payout === null ? "" : money(claim.payout)}
      </td>
    </tr>
  );
}

export function QueuePage() {
  const queue = useResource<QueueRow[]>(paths.claims, true);
  const run = useResource<Run | null>(paths.latestDispatch, true);
  const loading = stillLoading(queue, run);
  return (
    <>
      <PageHeader title="Claims queue">
        The claims as they come in, and where each stands. Start a dispatch to
        have the agent work the queue.
      </PageHeader>
      {queue.state === "loaded" && !loading ? (
        <Queue claims={queue.data} run={run} />
      ) : (
        <Pending resource={loading ?? queue} />
      )}
    </>
  );
}

function Queue({
  claims,
  run,
}: Readonly<{ claims: QueueRow[]; run: Resource<Run | null> }>) {
  return (
    <>
      <Counts claims={claims} />
      <RunPanel run={run} />
      <div className="panel table-panel">
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Customer</th>
              <th>Type</th>
              <th>Summary</th>
              <th className="amount">Claimed</th>
              <th>Submitted</th>
              <th>Status</th>
              <th>Decision</th>
              <th className="amount">Payout</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((claim) => (
              <Row key={claim.claim_id} claim={claim} />
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
