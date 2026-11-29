import {
  startTransition,
  useActionState,
  useState,
  type SubmitEvent,
} from "react";
import {
  failure,
  sendBack,
  signOff,
  type Calculation,
  type Claim,
  type Decision,
  type SentBackDecision,
} from "./api";
import { useHandler } from "./auth";
import { DecisionBadge } from "./components";
import { moment, money } from "./format";

/** A senior handler's review of a held approval: a sign-off, which pays it, or a
 * send back to the agent with a note. */
function ReviewForm({ claimId }: Readonly<{ claimId: string }>) {
  const handler = useHandler();
  const [note, setNote] = useState("");
  const [error, send, sending] = useActionState<
    string | null,
    () => Promise<unknown>
  >(failure, null);
  const allowed = handler.can_approve_over_limit;
  const idle = !allowed || sending || error === "";

  const act = (write: () => Promise<unknown>) => {
    startTransition(() => {
      send(write);
    });
  };
  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault();
    act(() => sendBack(claimId, note));
  };

  return (
    <form className="sign-off" onSubmit={submit}>
      <p className="muted">
        {allowed
          ? `You sign off or send back as ${handler.name}.`
          : `${handler.name} can't sign off payouts over the limit or send them back. Ask a senior handler.`}
      </p>
      <button
        type="button"
        disabled={idle}
        onClick={() => {
          act(() => signOff(claimId));
        }}
      >
        Sign off
      </button>
      <label htmlFor="note">Note for the agent</label>
      <textarea
        id="note"
        rows={2}
        required
        maxLength={1000}
        value={note}
        disabled={idle}
        placeholder="What the agent should look at again, to send it back"
        onChange={(event) => {
          setNote(event.target.value);
        }}
      />
      <button
        type="submit"
        className="send-back"
        disabled={idle || note.trim() === ""}
      >
        Send back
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
  if (claim.status === "waiting_for_sign_off" && claim.copy_of) {
    return (
      <p className="payment">
        Held for a sign-off, which a copy for an evaluation never gets.
      </p>
    );
  }
  if (claim.status === "waiting_for_sign_off") {
    const refusedByGateway =
      decision !== null && decision.payout <= decision.approval_limit;
    return (
      <>
        <p className="payment">
          {refusedByGateway
            ? "The Gateway refused the payment, so it waits for a handler's sign-off."
            : "The payment is held until a handler signs off."}
        </p>
        <ReviewForm claimId={claim.claim_id} />
      </>
    );
  }
  return decision?.decision === "approve" ? (
    <p className="payment">Not paid yet.</p>
  ) : null;
}

/** An approval's calculation, line by line, down to its payout. */
function CalculationTable({
  calculation,
}: Readonly<{ calculation: Calculation }>) {
  return (
    <table className="calculation">
      <caption>Calculation</caption>
      <tbody>
        {calculation.lines.map((line, index) => (
          <tr key={`${String(index)} ${line.step}`}>
            <th scope="row">{line.step}</th>
            <td className="mono">{money(line.amount)}</td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr>
          <th scope="row">Payout</th>
          <td className="mono">{money(calculation.payout)}</td>
        </tr>
      </tfoot>
    </table>
  );
}

/** A decision in a line: the decision, its payout and the section it rests on. */
function DecisionLine({
  decision,
}: Readonly<{ decision: Pick<Decision, "decision" | "payout" | "section"> }>) {
  return (
    <p className="decision">
      <DecisionBadge decision={decision.decision} />
      <span className="mono payout">{money(decision.payout)}</span>
      <span className="muted">Section {decision.section}</span>
    </p>
  );
}

/** A decision a senior handler sent back to the agent, with their note. */
function SentBack({ sentBack }: Readonly<{ sentBack: SentBackDecision }>) {
  return (
    <article className="sent-back" aria-label="Sent back">
      <h3>Sent back</h3>
      <DecisionLine decision={sentBack} />
      <p>{sentBack.reason}</p>
      <blockquote className="note">{sentBack.note}</blockquote>
      <p className="muted">
        Sent back by {sentBack.sent_back_by} on {moment(sentBack.sent_back_at)}
      </p>
    </article>
  );
}

export function DecisionPanel({ claim }: Readonly<{ claim: Claim }>) {
  const { decision } = claim;
  return (
    <section className="panel">
      <h2>Decision</h2>
      {decision ? (
        <>
          <DecisionLine decision={decision} />
          <p>{decision.reason}</p>
          {decision.calculation && (
            <CalculationTable calculation={decision.calculation} />
          )}
          <p className="muted">
            Decided by {decision.decided_by} on {moment(decision.decided_at)},
            under claims manual version {decision.manual_version}
          </p>
          <PaymentLine claim={claim} />
        </>
      ) : (
        <p className="muted">
          {claim.status === "sent_back"
            ? "Sent back to the agent, which hasn't taken it up yet. The next dispatch works on it."
            : "No decision yet."}
        </p>
      )}
      {claim.sent_back_decisions.map((sentBack, index) => (
        <SentBack
          key={`${String(index)} ${sentBack.sent_back_at}`}
          sentBack={sentBack}
        />
      ))}
    </section>
  );
}
