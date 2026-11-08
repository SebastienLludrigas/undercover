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

- One run works the whole queue. We start the agent once and it works every waiting claim, in the order it chooses, then finishes with a short summary for the handlers. A run can be capped at a number of claims, with the rest left waiting, and the agent can also work one named claim.
- The agent plans each run as a to-do list and keeps it up to date, with each item to do, in progress, done or left for a handler.
- The agent hands each claim to a helper that works that one claim from a clean start and reports back in a line: the decision and payout, or what went wrong. Every step on a claim is recorded on that claim.
- One bad claim never stops the run or leaves a claim stuck in progress. A claim that fails before it is decided goes back in the queue to be tried again, and a claim that fails twice is left for a handler. Before it finishes, the agent checks that it has not missed a waiting claim within its cap.
- The agent pays the approvals itself. An approval over the limit pauses for a handler's sign-off, with the agent's work on it kept. Once a handler signs off on the dashboard, the agent picks the claim back up where it paused and pays it, with the handler's name and the time on the payment.
- When the agent is stopped partway, by a crash or a restart, nothing is lost. The next time it runs, it first closes the run that stopped, then carries on each claim left in progress from where it stopped, including a claim signed off while it was away. This is not a new attempt, and it doesn't count against the new run's cap.
- No claim is decided or paid twice, even when the agent is stopped just after deciding or paying it.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, decided or left for a handler.
- The current run: its to-do list as the agent works through it, and its summary at the end.
- Each claim in full, with the agent's decision and its reasons, and the sections of the wording and the manual the agent read.
- What the agent is doing on a claim while it works, step by step, including anything that went wrong.
- The agent's instructions for running the queue and for working a claim, read only.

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