# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- read the claim and the customer's policy and claim history
- find and read the sections of the policy wording and the claims manual the claim needs, the way a handler looks them up
- approve, decline or refer the claim
- work out the payout when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy

Our goal is to handle claims straight through, as accurately as our handlers do.

## Running the queue

- A handler starts a dispatch from the queue page, with N claim agents at once, from 1 to 25. A dispatch carries on every claim left in progress and works every waiting claim, oldest submitted first, N at a time, then finishes with a summary for the handlers built from our records: the claims approved, declined and referred, the payouts waiting for a sign-off, the claims left for a handler and any left for the next dispatch. The agent can also work one named claim.
- One dispatch or evaluation runs at a time. Starting another while one is running is refused.
- Each claim agent works one claim from a clean start and reports back in a line: the decision and payout, or what went wrong. Every step on a claim is recorded on that claim.
- One bad claim never stops the dispatch. When the model is rate limited or times out, the claim waits and carries on as the same attempt, three tries in all, and after that it stays in progress for the next dispatch. A claim that fails before it is decided goes back in the queue and is tried once more in the same dispatch, and a claim that fails twice is left for a handler.
- The cost of every model call, and the time the agent spends on every claim, are recorded with the dispatch or evaluation they happened in. A wait for a sign-off is not counted.
- The agent pays the approvals itself. An approval over the limit pauses for a handler's sign-off, with the agent's work on it kept. Once a handler signs off on the dashboard, the agent picks the claim back up where it paused and pays it, with the handler's name and the time on the payment.
- When the agent is stopped partway, by a crash or a restart, nothing is lost. The dispatch it was working shows as stopped, and the next dispatch carries on each claim left in progress from where it stopped, including a claim signed off while it was away. This is not a new attempt.
- No claim is decided or paid twice, even when the agent is stopped just after deciding or paying it.
- A handler starts an evaluation from the Scoreboard, of our evaluation set or the held-out set, all of it or its five tiny claims, with N claim agents at once. It works copies of the claims, kept apart from the queue: the queue is the same before and after, nobody signs off a copy, and the agent never sees our handlers' decisions. Each evaluation is scored against them.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, decided or left for a handler.
- The latest dispatch: whether it is running, finished or stopped, its N, its model cost and time, its claims as they are worked, and its summary at the end.
- Each claim in full, with the agent's decision and its reasons, and the sections of the wording and the manual the agent read.
- What the agent is doing on a claim while it works, step by step, including anything that went wrong.
- The scoreboard: every evaluation with its set, N, model and status, how often its decisions match our handlers', how often its payouts do too, what its mistakes would cost us, how many claims it handles straight through, and its model cost and time. Each evaluation opens to its claims, with the agent's decision beside the handler's and its misses marked.
- The agent's instructions for working a claim, read only.

## Rules

- A payout over $1,000 needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Decisions follow the policy wording and the claims manual. The wording always comes first.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No sign-in. Everyone who uses the screens sees everything.
- No real payments.
- No messages to customers.