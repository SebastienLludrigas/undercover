import { startTransition, useActionState } from "react";
import { Link } from "react-router";
import { answerConfirmation, failure } from "./api";
import type { Confirmation, ConfirmationAnswer, Turn } from "./copilotTypes";
import { money } from "./format";
import { outcome } from "./copilotSteps";

function Facts({ card }: Readonly<{ card: Confirmation }>) {
  return (
    <dl className="confirmation-facts">
      <dt>Claim</dt>
      <dd>
        <Link to={`/claims/${card.claim_id}`} className="mono">
          {card.claim_id}
        </Link>
      </dd>
      <dt>Customer</dt>
      <dd>{card.customer_name}</dd>
      <dt>Payout</dt>
      <dd className="mono confirmation-payout">{money(card.payout)}</dd>
      <dt>The agent's reason</dt>
      <dd>{card.reason}</dd>
    </dl>
  );
}

/** The card that asks the handler to confirm a sign-off: the claim, its
 * customer, the payout and the agent's reason, then Sign off and pay or Cancel
 * while the turn waits, and once answered, on a plain surface, what came of the
 * answer. An answer the Copilot doesn't take leaves the card waiting, with why
 * under it. */
export function ConfirmationCard({
  turn,
  card,
  onAnswered,
}: Readonly<{ turn: Turn; card: Confirmation; onAnswered: () => void }>) {
  const [error, act, answering] = useActionState(failure, "");

  const answer = (given: ConfirmationAnswer) => {
    startTransition(() => {
      act(async () => {
        try {
          await answerConfirmation(turn.turn_id, given);
        } finally {
          onAnswered();
        }
      });
    });
  };

  const waiting = turn.status === "waiting";
  return (
    <section
      className={waiting ? "confirmation" : "confirmation answered"}
      aria-label="Confirm the sign-off"
    >
      <p className="confirmation-title">
        {waiting ? "Sign off this payout?" : "Payout sign-off"}
      </p>
      <Facts card={card} />
      {waiting ? (
        <div className="confirmation-buttons">
          <button
            type="button"
            className="primary"
            disabled={answering}
            onClick={() => {
              answer("sign_off");
            }}
          >
            Sign off and pay
          </button>
          <button
            type="button"
            className="secondary"
            disabled={answering}
            onClick={() => {
              answer("cancel");
            }}
          >
            Cancel
          </button>
        </div>
      ) : (
        <p className="confirmation-outcome">{outcome(turn)}</p>
      )}
      {error && !answering && <p className="error">{error}</p>}
    </section>
  );
}
