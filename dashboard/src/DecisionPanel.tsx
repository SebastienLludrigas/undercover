import { startTransition, useActionState, type SubmitEvent } from "react";
import { failure, signOff, type Claim } from "./api";
import { useHandler } from "./auth";
import { DecisionBadge } from "./components";
import { moment, money } from "./format";

function SignOffForm({ claimId }: Readonly<{ claimId: string }>) {
  const handler = useHandler();
  const [error, send, sending] = useActionState<
    string | null,
    () => Promise<unknown>
  >(failure, null);
  const signedOff = error === "";
  const allowed = handler.can_approve_over_limit;

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    startTransition(() => {
      send(() => signOff(claimId));
    });
  };

  return (
    <form className="sign-off" onSubmit={submit}>
      <p className="muted">
        {allowed
          ? `You sign off as ${handler.name}.`
          : `${handler.name} can't sign off payouts over the limit. Ask a senior handler.`}
      </p>
      <button type="submit" disabled={!allowed || sending || signedOff}>
        Sign off
      </button>
      {error && !sending && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </form>
  );
}

function PaymentLine({ claim }: Readonly<{ claim: Claim }>) {
  const { decision, payment } = claim;
  if (payment?.signed_off_by && payment.signed_off_at) {
    return (
      <p className="payment">
        Paid {money(payment.amount)}, signed off by {payment.signed_off_by} on{" "}
        {moment(payment.signed_off_at)}
      </p>
    );
  }
  if (payment) return <p className="payment">Paid {money(payment.amount)}</p>;
  if (decision?.signed_off_by && decision.signed_off_at) {
    return (
      <p className="payment">
        Signed off by {decision.signed_off_by} on{" "}
        {moment(decision.signed_off_at)}. The agent is paying it.
      </p>
    );
  }
  if (claim.status === "waiting_for_sign_off" && claim.copy_of) {
    return (
      <p className="payment">
        Held for a sign-off, which a copy for an evaluation never gets.
      </p>
    );
  }
  if (claim.status === "waiting_for_sign_off") {
    return (
      <>
        <p className="payment">
          The payment is held until a handler signs off.
        </p>
        <SignOffForm claimId={claim.claim_id} />
      </>
    );
  }
  return decision?.decision === "approve" ? (
    <p className="payment">Not paid yet.</p>
  ) : null;
}

export function DecisionPanel({ claim }: Readonly<{ claim: Claim }>) {
  const { decision } = claim;
  return (
    <section className="panel">
      <h2>Decision</h2>
      {decision ? (
        <>
          <p className="decision">
            <DecisionBadge decision={decision.decision} />
            <span className="mono payout">{money(decision.payout)}</span>
            <span className="muted">Section {decision.section}</span>
          </p>
          <p>{decision.reason}</p>
          <PaymentLine claim={claim} />
        </>
      ) : (
        <p className="muted">No decision yet.</p>
      )}
    </section>
  );
}
