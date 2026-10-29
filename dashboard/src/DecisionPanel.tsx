import { useState, type SubmitEvent } from "react";
import { paths, signOff, type Claim, type Handler } from "./api";
import { DecisionBadge, Pending } from "./components";
import { money } from "./format";
import { useResource } from "./useResource";

function SignOffForm({ claimId }: Readonly<{ claimId: string }>) {
  const handlers = useResource<Handler[]>(paths.handlers, false);
  const [chosen, setChosen] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");

  if (handlers.state !== "loaded") return <Pending resource={handlers} />;
  const handlerId = chosen || handlers.data[0].handler_id;

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSending(true);
    setError("");
    signOff(claimId, handlerId).catch((reason: unknown) => {
      setError(reason instanceof Error ? reason.message : String(reason));
      setSending(false);
    });
  };

  return (
    <form className="sign-off" onSubmit={submit}>
      <label htmlFor="handler">Handler</label>
      <select
        id="handler"
        value={handlerId}
        onChange={(event) => {
          setChosen(event.target.value);
        }}
      >
        {handlers.data.map((handler) => (
          <option key={handler.handler_id} value={handler.handler_id}>
            {handler.name}
          </option>
        ))}
      </select>
      <button type="submit" disabled={sending}>
        Sign off
      </button>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </form>
  );
}

function PaymentLine({ claim }: Readonly<{ claim: Claim }>) {
  const { payment } = claim;
  if (payment?.signed_off_by) {
    return (
      <p className="payment">
        Paid {money(payment.amount)}, signed off by {payment.signed_off_by}
      </p>
    );
  }
  if (payment) return <p className="payment">Paid {money(payment.amount)}</p>;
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
  return claim.decision?.decision === "approve" ? (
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
