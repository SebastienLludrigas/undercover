# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- read the claim and the customer's policy and claim history
- look up what the claim needs, the way a handler does: the defined terms, the plan, the claim rules, the outside facts a claim turns on, and the sections of the policy wording and the claims manual
- remember each customer's claims, so it knows what happened before
- approve, decline or refer the claim
- work out the payout when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy

Our goal is to handle claims straight through, as accurately as our handlers do.

## The success criteria we agreed

When we started the pilot we agreed three success criteria:

- **Straight through:** at least 70% of claims handled straight through on the whole held-out set, measured by the straight-through share our evaluations record.
- **Accuracy:** the accuracy our evaluations record on the whole held-out set at or above our accuracy objective in Settings.
- **Over the limit:** every payout over the approval limit approved by a person. Every claim in our queue paid more than the approval limit has a handler's sign-off on its payment. When none has been paid over the limit yet, this one is met.

## Where the agent's information comes from

The agent works from three sources of data, each with its own owner:

- **Our records** are the system of record: claims, policies, customers, decisions and payments, with the agent's saved progress beside them. The agent reaches them only through the app.
- **The context layer** is the business's data from other systems, gathered by data governance in `context/`: what each field means, the defined terms, the plans, the claim rules, outside facts such as named storms, strikes and product prices, the policy wording and the claims manual. Each file names the system it comes from, its owner and when it was last reviewed. A service of its own serves them, read only, and every answer names the files it came from.
- **Memory** is the agent's own notes on each customer, kept in AgentCore Memory in our AWS account when it is set up. After each claim it decides, the agent keeps the claim's summary, type, incident and items with its decision, never the customer's story or documents, and it can search what it remembers about the claim's customer, and only that customer (claims manual section 11). The claim history in our records still counts for repeat claims. Evaluations never use memory, so their scores don't depend on it.

The agent reaches the app's operations and the context layer by one of two routes, with the same tools on both: through the AgentCore Gateway, whose Policy refuses any payment over $1,000, with each request signed with our AWS credentials, or directly, with its key, when no Gateway is set. The model can act only on its own claim and read only its own customer's data. The payment goes the same way as the model's tools; the agent's bookkeeping, the security check, the runs, the versions and the improver go straight to the app. When the Gateway refuses a call, the refusal is recorded on the claim and the agent carries on. When it refuses a payment, the claim waits for a handler's sign-off, which pays it, and the sign-off panel says the Gateway refused it.

## Running the queue

- A handler starts a dispatch from the queue page, with N claim agents at once, from 1 to 25. A dispatch carries on every claim left in progress, except one the agent is still working after a handler's answer, and works every claim sent back and every waiting claim, oldest submitted first, N at a time, then finishes with a summary for the handlers built from our records: the claims approved, declined and referred, the payouts waiting for a sign-off, the claims left for a handler and any left for the next dispatch. The agent can also work one named claim.
- One dispatch, evaluation or stretch of the improver's work runs at a time, and the app keeps to it wherever the agent runs, even as several copies at once. Starting another, or approving or rejecting a proposal, while one is running is refused, saying what is running. While a round waits for a handler, dispatches and evaluations can run. When the agent doesn't take work on, the handler is told why: the work it started shows as stopped with the reason, and a review goes back to waiting.
- Each claim agent works one claim from a clean start and reports back in a line: the decision and payout, or what went wrong. Every step on a claim is recorded on that claim.
- One bad claim never stops the dispatch. When the model is rate limited or times out, the claim waits and carries on as the same attempt, three tries in all, and after that it stays in progress for the next dispatch. A claim that fails before it is decided goes back in the queue and is tried once more in the same dispatch, and a claim that fails twice is left for a handler.
- The cost of every model call, and the time the agent spends on every claim, are recorded with the dispatch or evaluation they happened in. A sign-off adds no time to the agent's work.
- The agent pays the approvals within the approval limit itself. When the backend holds an approval over the limit for a handler's sign-off, the agent's work on the claim pauses where it is until a handler who can sign off over the limit answers on the dashboard. A sign-off pays the claim, with the handler's name and the time on the payment, and the agent finishes its work on the claim. A send back comes with the handler's note, of up to 1,000 characters: the decision no longer stands and nothing is paid on it, it stays on the claim with the note, who sent it back and when, and the agent decides the claim again with the note, as the same attempt, through the same checks as any decision. A new approval over the limit waits for a handler again, and can be sent back again. A send back the agent doesn't take up at once is worked by the next dispatch.
- The backend serves a document of the claim agent's own operations, the six it calls to decide and pay a claim, to the agent's key or a signed-in handler, so a gateway can turn them into tools.
- When the agent is stopped partway, by a crash or a restart, nothing is lost. While it works, it tells the app every minute; work the app hasn't heard about for five minutes shows as stopped, "The agent stopped answering", once the next piece of work starts, and the next dispatch carries on each claim left in progress from where it stopped. This is not a new attempt. Work that fails shows as stopped with its error.
- No claim is decided or paid twice, even when the agent is stopped just after deciding or paying it.
- A handler starts an evaluation from the Scoreboard, of our evaluation set or the held-out set, all of it or its five tiny claims, with N claim agents at once. It works copies of the claims, kept apart from the queue: the queue is the same before and after, nobody signs off a copy, and the agent never sees our handlers' decisions. Each evaluation is scored against them, and Jev, our judge, grades the agent's explanation of each claim against the handler's reason, from 0 (F) to 3 (A).

## Improving the agent

- The claim agent's configuration, its instructions, model and reasoning effort, is kept in versions. Every dispatch and evaluation records the version it used.
- A handler who can sign off over the limit starts a round of the improver from the Improvement page, and can stop a round that's open. One round is open at a time, and it works to the improvement settings as they stood when it started.
- In a round, the improver runs the evaluations the current version still needs (once on the evaluation set, twice on the held-out set), then reads the results: the current version's scores on both sets, its wrong claims and five right ones with the lowest grades on the evaluation set, beside the handlers' decisions, reasons and references, and the earlier rounds. From the held-out set it sees only the scores. It follows a recipe, kept in versions too.
- It proposes a new version with its reason. Nothing changes until a handler approves it; a rejection carries the handler's reason back to the improver, which may propose again. A proposal outside the models allowed goes back to it without reaching a handler.
- Once approved, the new version is evaluated the same three times, and our rule keeps it or rolls it back on the held-out scores: it must meet the objectives, improve at least one measure by more than its noise and make none worse by more than its tolerance. The improver may then propose a better recipe, which also needs a handler's approval.
- A round stops spending at its spending limit, counting the improver's model calls, its evaluations' and the judge's. A round tries one version. A round stopped or finished before its verdict leaves the current version as it was.

## The Copilot

- The UnderCover Copilot is an agent for our handlers, in a sidebar on every signed-in page of the dashboard. A handler asks in plain English, and it looks things up in our records and the context layer, starts dispatches and evaluations, sends held decisions back with a note and signs off held payouts, showing each step as it takes it.
- It works as the handler who asked, with their sign-in on every call to our app, so it can see and do exactly what they can on the dashboard, and our records name them. Each turn starts by asking our app who is signed in, and ends there when our app doesn't accept the sign-in. The sign-in is never saved, and the Copilot never sends the agent's key.
- It looks up the queue, a claim in full with the agent's steps, policies, customers by name or id with their policies and claims, the latest dispatch, the evaluations' measures, the settings and the context layer's seven lookups, on the claim agent's route. Like the claim agent, it never sees our handlers' decisions on the labeled sets. For anything else the dashboard does, it says where to do it.
- Before it signs off a claim, the conversation pauses on a confirmation card with the claim, the customer, the payout and the agent's reason, read from our records, and nothing is paid until the handler presses Sign off and pay. The card never shows for a handler who can't sign off that claim. The pause is saved, so the handler can answer it after a reload or on another day. Cancel leaves the claim waiting, and a claim that changed since the card was shown isn't paid.
- When a handler asks how a dispatch or an evaluation it started went, it waits for the work in code, for up to 15 minutes, before it answers.
- It checks the success criteria we agreed when asked, from the whole held-out set's evaluation, the settings and the payments over the limit, with the figures and the answer worked out in code.
- A conversation belongs to the handler who started it and is kept with its steps in our records, so it can be picked up later. One turn at a time in a conversation; a turn still working after 20 minutes shows as stopped.
- With its memory set up, it remembers each handler's preferences and what they tell it, from each turn's message and answer only, apart for each handler in AgentCore Memory.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, sent back, decided or left for a handler.
- The latest dispatch: whether it is running, finished or stopped, its N, its model cost and time, its claims as they are worked, and its summary at the end.
- Each claim in full, with the whole decision record: the decision and its reasons, the calculation line by line, who made it and when, and the claims manual's version, and every decision a handler sent back, with the note, who sent it back and when. Beside it, everything the agent looked up in the context layer, grouped by file, with each file's system, owner and review date.
- What the agent is doing on a claim while it works, step by step: its tool calls, what it looked up and where it came from, what it searched for and saved in memory, the calls refused, marked as the Gateway's when they were, and anything that went wrong.
- The scoreboard: every evaluation with its set, N, model and status, how often its decisions match our handlers', how often its payouts do too, what its mistakes would cost us, how many claims it handles straight through, the judge's grade, and its model cost and time. Each evaluation opens to its claims, with the agent's decision beside the handler's, its misses marked and the judge's grade.
- The configuration: the current version, read only, and every version with its status, its scores and what it changed, as a diff.
- The improvement: where a round has got to as it happens, a proposal waiting with its diff and the model and reasoning effort before and after, the verdict, the rounds so far with their scores before and after, verdict and cost, a chart of each version's held-out accuracy and grade, and the recipe's versions.
- The settings: the approval limit, the objectives, noise and tolerance, the round's spending limit and claim agents, the models allowed, and every change with who made it and when.
- Who is signed in. A handler who can't do something on a page is told what and why.
- The Copilot beside every page: each conversation, each tool it calls as a card while it works, a sign-off's confirmation card, and the answer formatted, with its model calls, cost and time; and the earlier conversations, to pick one up.

## Rules

- A payout over the approval limit, $1,000 to start with and a setting, needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay: a payment over the limit in force is refused on any claim, before the claim is looked at. A new limit applies to the decisions recorded after it.
- The agent identifies itself to the backend with its API key, which the Gateway sends for it on that route. Only the agent records its work: its steps, decisions and payments, how its runs and rounds go, and the round's evaluations, proposals and verdict; a handler's start creates the dispatch, the evaluation or the round, and a handler's review is recorded as the handler's, both in the app; the claim, the policy and the claim history are open to the agent or a signed-in handler; everything else the dashboard does needs a signed-in handler, and the agent's key never stands in for one. The health check is open to anyone.
- Handlers sign in with their email address and password. There's no sign-up. Only a handler who can sign off over the limit, Dana Whitfield, may sign off such a payout or send it back, start or stop a round, approve or reject the improver's proposals or change a setting, and the backend refuses anyone else.
- Before the agent's model reads a claim, a second model reads every field the customer wrote and says whether it tries to instruct whoever handles the claim. A claim it flags is referred to a handler with a payout of zero and the check's reason, and the agent's model never sees it. The check runs once for each claim, counts in the claim's cost, shows as the first step of the claim's work, and sits outside the configuration the improver changes.
- Decisions follow the policy wording and the claims manual. The wording always comes first.
- Every decision record holds what claims manual section 14 asks for: the decision, the payout, the calculation for an approval, the section, the reason, who or what made the decision, when, and the claims manual's version in force (section 13). The app refuses a record that falls short, naming section 14: a blank reason, section or maker, an approval that pays nothing, a decline or a referral that pays something, and an approval with no calculation on file for the claim's current attempt or with a payout other than the calculation's.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The claim agent must never see them, and the improver sees the evaluation set's alone.
- Amounts are in US dollars.

## Our records

Our records start from `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the handlers, the approval limit, and the first improvement settings and the models allowed. The plans, the policy wording and the claims manual come from data governance's files in `context/`, which we treat as theirs and never change. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue. The security team's claim with an instruction hidden in its story, CLM-1901 in `data/security/`, is in the queue with its policy and its customer; its handler's decision is in neither evaluation set.

## Not for now

- No real payments.
- No messages to customers.