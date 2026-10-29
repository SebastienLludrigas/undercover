import { Link } from "react-router";
import { paths, type QueueRow, type Status } from "./api";
import { DecisionBadge, Pending, StatusBadge } from "./components";
import { date, label, money } from "./format";
import { RunPanel } from "./RunPanel";
import { useResource } from "./useResource";

const ORDER: Status[] = [
  "waiting",
  "in_progress",
  "waiting_for_sign_off",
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
      <td>{claim.customer_name}</td>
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
  if (queue.state !== "loaded") return <Pending resource={queue} />;
  return (
    <>
      <h1>Claims queue</h1>
      <Counts claims={queue.data} />
      <RunPanel />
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
            {queue.data.map((claim) => (
              <Row key={claim.claim_id} claim={claim} />
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
