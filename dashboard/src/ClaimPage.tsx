import { Link, useParams } from "react-router";
import {
  paths,
  type Claim,
  type ClaimHistory,
  type Policy,
  type Step,
} from "./api";
import { PageHeader, Pending, StatusBadge } from "./components";
import { DecisionPanel } from "./DecisionPanel";
import { date, label, money } from "./format";
import { SectionsRead } from "./SectionsRead";
import { Steps } from "./Steps";
import { stillLoading, useResource, type Resource } from "./useResource";

function Story({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel">
      <h2>Story</h2>
      <p>{claim.story}</p>
      <dl className="facts">
        <dt>Type</dt>
        <dd>{label(claim.claim_type)}</dd>
        <dt>Incident</dt>
        <dd>
          {date(claim.incident_date)}, {claim.incident_location}
        </dd>
        <dt>Submitted</dt>
        <dd>{date(claim.submitted_on)}</dd>
      </dl>
    </section>
  );
}

function Items({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel">
      <h2>Items claimed</h2>
      <table>
        <tbody>
          {claim.items.map((item) => (
            <tr key={item.description}>
              <td>{item.description}</td>
              <td>{label(item.category)}</td>
              <td className="mono amount">{money(item.amount)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th colSpan={2}>Total</th>
            <td className="mono amount">{money(claim.amount_claimed)}</td>
          </tr>
        </tfoot>
      </table>
    </section>
  );
}

function Documents({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel">
      <h2>Documents</h2>
      {claim.documents.map((document) => (
        <article key={document.name} className="document">
          <h3>
            {document.name}{" "}
            <span className="muted">{label(document.type)}</span>
          </h3>
          <p>{document.content}</p>
        </article>
      ))}
    </section>
  );
}

function PolicyPanel({
  policyId,
  policy,
}: Readonly<{ policyId: string; policy: Resource<Policy> }>) {
  if (policy.state !== "loaded") return <Pending resource={policy} />;
  const { plan, add_ons, purchased_on, trip, travelers } = policy.data;
  return (
    <section className="panel">
      <h2>
        Policy <span className="mono muted">{policyId}</span>
      </h2>
      <dl className="facts">
        <dt>Plan</dt>
        <dd>{label(plan)}</dd>
        <dt>Add-ons</dt>
        <dd>{add_ons.length ? add_ons.map(label).join(", ") : "None"}</dd>
        <dt>Purchased</dt>
        <dd>{date(purchased_on)}</dd>
        <dt>Trip</dt>
        <dd>
          {trip.destination}, {date(trip.departs_on)} to {date(trip.returns_on)}
        </dd>
        <dt>Trip cost</dt>
        <dd className="mono">{money(trip.trip_cost)}</dd>
        <dt>Travelers</dt>
        <dd>{travelers.join(", ")}</dd>
      </dl>
    </section>
  );
}

function HistoryPanel({
  history,
}: Readonly<{ history: Resource<ClaimHistory> }>) {
  if (history.state !== "loaded") return <Pending resource={history} />;
  const { name, customer_since, previous_claims } = history.data;
  return (
    <section className="panel">
      <h2>{name}</h2>
      <p className="muted">Customer since {date(customer_since)}</p>
      <h3>Earlier claims</h3>
      {previous_claims.length === 0 && <p>No earlier claims.</p>}
      <ul className="history">
        {previous_claims.map((claim) => (
          <li key={claim.claim_id}>
            <span className="mono">{claim.claim_id}</span>{" "}
            <span className="muted">{date(claim.filed_on)}</span>
            <p>
              {claim.summary}. {label(claim.outcome)},{" "}
              <span className="mono">{money(claim.amount_paid)}</span> paid.
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ClaimView({ claim }: Readonly<{ claim: Claim }>) {
  const steps = useResource<Step[]>(paths.steps(claim.claim_id), true);
  const history = useResource<ClaimHistory>(
    paths.claimHistory(claim.customer_id),
    false,
  );
  const policy = useResource<Policy>(paths.policy(claim.policy_id), false);
  const loading = stillLoading(steps, history, policy);
  return (
    <>
      <PageHeader
        title={
          <>
            <span className="mono">{claim.claim_id}</span>{" "}
            <StatusBadge status={claim.status} />
          </>
        }
      >
        {claim.summary}
      </PageHeader>
      {claim.copy_of && (
        <p className="muted">A copy of {claim.copy_of} for an evaluation.</p>
      )}
      {loading ? (
        <Pending resource={loading} />
      ) : (
        <div className="columns">
          <div className="stack">
            <DecisionPanel claim={claim} />
            <Steps steps={steps} />
            <Story claim={claim} />
            <Items claim={claim} />
            <Documents claim={claim} />
          </div>
          <div className="stack">
            <SectionsRead steps={steps} />
            <HistoryPanel history={history} />
            <PolicyPanel policyId={claim.policy_id} policy={policy} />
          </div>
        </div>
      )}
    </>
  );
}

export function ClaimPage() {
  const { claimId = "" } = useParams();
  const claim = useResource<Claim>(paths.claim(claimId), true);
  if (claim.state === "missing") {
    return (
      <PageHeader title="Claim not found">
        There's no claim {claimId}. <Link to="/">Back to the queue</Link>
      </PageHeader>
    );
  }
  if (claim.state !== "loaded") return <Pending resource={claim} />;
  return <ClaimView claim={claim.data} />;
}
