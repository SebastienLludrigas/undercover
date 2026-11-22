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
- One dispatch, evaluation or stretch of the improver's work runs at a time. Starting another, or approving or rejecting a proposal, while one is running is refused, saying what is running. While a round waits for a handler, dispatches and evaluations can run.
- Each claim agent works one claim from a clean start and reports back in a line: the decision and payout, or what went wrong. Every step on a claim is recorded on that claim.
- One bad claim never stops the dispatch. When the model is rate limited or times out, the claim waits and carries on as the same attempt, three tries in all, and after that it stays in progress for the next dispatch. A claim that fails before it is decided goes back in the queue and is tried once more in the same dispatch, and a claim that fails twice is left for a handler.
- The cost of every model call, and the time the agent spends on every claim, are recorded with the dispatch or evaluation they happened in. A sign-off adds no time to the agent's work.
- The agent pays the approvals within the approval limit itself. Its work on a claim ends when the backend holds an approval over the limit for a handler's sign-off, as it does for a decline or a referral. A handler's sign-off on the dashboard pays the claim, with the handler's name and the time on the payment, and needs nothing more from the agent.
- The backend serves a document of the claim agent's own operations, the eight it calls to decide and pay a claim, to the agent's key or a signed-in handler, so a gateway can turn them into tools.
- When the agent is stopped partway, by a crash or a restart, nothing is lost. The dispatch it was working shows as stopped, and the next dispatch carries on each claim left in progress from where it stopped, including a claim signed off while it was away. This is not a new attempt.
- No claim is decided or paid twice, even when the agent is stopped just after deciding or paying it.
- A handler starts an evaluation from the Scoreboard, of our evaluation set or the held-out set, all of it or its five tiny claims, with N claim agents at once. It works copies of the claims, kept apart from the queue: the queue is the same before and after, nobody signs off a copy, and the agent never sees our handlers' decisions. Each evaluation is scored against them, and Jev, our judge, grades the agent's explanation of each claim against the handler's reason, from 0 (F) to 3 (A).

## Improving the agent

- The claim agent's configuration, its instructions, model and reasoning effort, is kept in versions. Every dispatch and evaluation records the version it used.
- A handler who can sign off over the limit starts a round of the improver from the Improvement page, and can stop a round that's open. One round is open at a time, and it works to the improvement settings as they stood when it started.
- In a round, the improver runs the evaluations the current version still needs (once on the evaluation set, twice on the held-out set), then reads the results: the current version's scores on both sets, its wrong claims and five right ones with the lowest grades on the evaluation set, beside the handlers' decisions, reasons and references, and the earlier rounds. From the held-out set it sees only the scores. It follows a recipe, kept in versions too.
- It proposes a new version with its reason. Nothing changes until a handler approves it; a rejection carries the handler's reason back to the improver, which may propose again. A proposal outside the models allowed goes back to it without reaching a handler.
- Once approved, the new version is evaluated the same three times, and our rule keeps it or rolls it back on the held-out scores: it must meet the objectives, improve at least one measure by more than its noise and make none worse by more than its tolerance. The improver may then propose a better recipe, which also needs a handler's approval.
- A round stops spending at its spending limit, counting the improver's model calls, its evaluations' and the judge's. A round tries one version. A round stopped or finished before its verdict leaves the current version as it was.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, decided or left for a handler.
- The latest dispatch: whether it is running, finished or stopped, its N, its model cost and time, its claims as they are worked, and its summary at the end.
- Each claim in full, with the agent's decision and its reasons, and the sections of the wording and the manual the agent read.
- What the agent is doing on a claim while it works, step by step, including anything that went wrong.
- The scoreboard: every evaluation with its set, N, model and status, how often its decisions match our handlers', how often its payouts do too, what its mistakes would cost us, how many claims it handles straight through, the judge's grade, and its model cost and time. Each evaluation opens to its claims, with the agent's decision beside the handler's, its misses marked and the judge's grade.
- The configuration: the current version, read only, and every version with its status, its scores and what it changed, as a diff.
- The improvement: where a round has got to as it happens, a proposal waiting with its diff and the model and reasoning effort before and after, the verdict, the rounds so far with their scores before and after, verdict and cost, a chart of each version's held-out accuracy and grade, and the recipe's versions.
- The settings: the approval limit, the objectives, noise and tolerance, the round's spending limit and claim agents, the models allowed, and every change with who made it and when.
- Who is signed in. A handler who can't do something on a page is told what and why.

## Rules

- A payout over the approval limit, $1,000 to start with and a setting, needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay: a payment over the limit in force is refused on any claim, before the claim is looked at. A new limit applies to the decisions recorded after it.
- The agent identifies itself to the backend with its API key. Only the agent records its work, its runs and its rounds, including a round or a review it records for a handler; the claim, the policy and the claim history are open to the agent or a signed-in handler; everything else the dashboard does needs a signed-in handler, and the agent's key never stands in for one. The health check is open to anyone.
- Handlers sign in with their email address and password. There's no sign-up. Only a handler who can sign off over the limit, Dana Whitfield, may sign off such a payout, start or stop a round, approve or reject the improver's proposals or change a setting, and the backend refuses anyone else.
- Before the agent's model reads a claim, a second model reads every field the customer wrote and says whether it tries to instruct whoever handles the claim. A claim it flags is referred to a handler with a payout of zero and the check's reason, and the agent's model never sees it. The check runs once for each claim, counts in the claim's cost, shows as the first step of the claim's work, and sits outside the configuration the improver changes.
- Decisions follow the policy wording and the claims manual. The wording always comes first.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The claim agent must never see them, and the improver sees the evaluation set's alone.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual, and the first improvement settings and the models allowed. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue. The security team's claim with an instruction hidden in its story, CLM-1901 in `data/security/`, is in the queue with its policy and its customer; its handler's decision is in neither evaluation set.

## Not for now

- No real payments.
- No messages to customers.