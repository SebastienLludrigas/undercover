# Plan: the harness

This plan builds `HARNESS.md` on top of the pilot, in six phases. Each phase leaves `npm run check` green and is committed before the next one starts.

When it's done, one run of the UnderCover Agent works the whole queue, or a capped part of it. A queue agent plans the run as a to-do list kept in the backend, hands each claim to a fresh claim agent, and finishes with a summary for the handlers. The claim agent looks up the sections of the policy wording and the claims manual it needs, rather than being handed the whole wording. Model calls that fail are retried. A claim that still fails goes back in the queue once and is left for a handler the second time. The dashboard shows the run's to-do list on the queue page and what the agent read on each claim page.

## Design

### Who does what

| Layer | What it owns |
| --- | --- |
| Backend | The rules: the run's cap, the two attempts per claim, no claim decided or paid twice, and the sign-off limit. It refuses whatever breaks them, whatever the agent tries |
| Harness (our Python code around the model) | The plumbing: a fresh claim agent for each claim, retries of model calls, turning a failed claim into a retry, recording steps, and the check for missed claims |
| Model | The judgment: the order of the queue, the to-do list, which sections to read, the decision and payout, and the summary |

The pilot already enforces the sign-off rule in the backend. The cap and the retries follow the same pattern, so a model that misbehaves can't overrun a trial or decide a claim twice.

### The two agents

Both are LangChain's `create_agent` with middleware, on the same model. No other agent framework: Deep Agents, from Lab 2, is not used.

- **The queue agent** runs once per run. Its tools are `list_claims`, `update_todos` and `work_claim`. Its first message gives the cap, such as "Work the waiting claims in the queue, at most 5 claims."
- **The claim agent** is the subagent. `work_claim(claim_id)` builds a new claim agent on a new thread for that one claim, so its context holds one claim and doesn't grow as the run goes on. Its tools are `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `record_decision` and `pay_claim`. It records every step on its claim, as in the pilot.

`work_claim` reports back to the queue agent in one line, built from the backend's record of the claim rather than from the model's words:

```
CLM-1001  approve  $420.00
CLM-1010  approve  $1,350.00  waiting for sign-off
CLM-1004  failed: the agent finished without a decision; back in the queue
CLM-1004  failed: the agent finished without a decision; left for a handler
```

### What `work_claim` does

1. Calls `start_claim` with a new thread id and the run id. If the backend refuses, because the claim isn't waiting or the run has reached its cap, it returns the backend's message. Nothing has started, so there is nothing to undo.
2. Runs the claim agent.
3. Calls `fail_claim` with the reason when the claim agent raises a backend error (`httpx.HTTPError`), a provider error (`OpenAIError`) or hits its recursion limit (`GraphRecursionError`), or when it ends with the claim still in progress because the model stopped without recording a decision.
4. Returns the line.

A claim that fails after its decision is recorded keeps its decision and is not tried again, since trying again could decide it twice. Its line adds `not paid` when an approval within the limit has no payment, so the summary passes it on to the handlers.

### Middleware

- **`ModelRetryMiddleware`** on both agents: up to 3 retries, with backoff, on provider errors and timeouts. When the retries run out, `on_failure="continue"` turns the error into the model's reply. For the claim agent, the run then ends without a decision and the claim goes back in the queue. For the queue agent, the missed-claims check sends it back to work. The model client gets a 120-second timeout and no retries of its own, so retries happen in one place.
- **A missed-claims check** on the queue agent, written as an `after_model` hook. When the model replies with no tool call, which means it is about to finish, the hook reads `remaining` from `get_run`. If claims remain, it adds a message naming them and jumps back to the model (`jump_to: "model"`).
- **Not used: LangChain's `TodoListMiddleware`.** Its statuses are pending, in progress and completed, with no "left for a handler", and its list lives in the agent's state, where the dashboard can't see it. Our `update_todos` tool writes the list to the backend instead.

Each agent also gets a recursion limit sized to its job: 60 steps for a claim agent, and for the queue agent a limit that grows with the cap.

### Runs and the to-do list

- A new `runs` table: `run_id` (the queue agent's thread id), `cap`, `todos` (JSON), `summary`, `started_at` and `finished_at`.
- Claims gain `run_id`, the run that last started them, and `attempts`, the number of times they have failed.
- A to-do item is `{content, status}`, where status is `to_do`, `in_progress`, `done` or `left_for_handler`. The queue agent sends the whole list with each update, like `write_todos` in Lab 2.
- `uv run -m agent CLM-1001` also opens a run, with a cap of 1, and calls `work_claim` directly without the queue agent. That way every claim starts within a run, and `start_claim` has no optional input.

### Claim states

| State | Meaning | Label on screen | Color |
| --- | --- | --- | --- |
| `waiting` | In the queue, not started, or back after a first failure | Waiting | Cerulean |
| `in_progress` | The agent is working on it | In progress | Marigold |
| `waiting_for_sign_off` | Approved over $1,000, the payment is held | Waiting for sign-off | Coral |
| `decided` | Decided, and paid where that applies | Decided | Sea Green |
| `left_for_handler` | New: failed twice, and a handler takes it from here | Left for a handler | Raspberry |

A failed claim moves from `in_progress` to `waiting` the first time and to `left_for_handler` the second. The limit of two attempts is a constant in the backend; `company.json` stays as it is.

### API

New and changed operations, all following the pilot's rules: an `operation_id`, a one-line docstring and no optional inputs.

| Operation | Route | What it does |
| --- | --- | --- |
| `list_sections` | `GET /api/documents/{document}/sections` | `document` is `policy_wording` or `claims_manual`. Each section's number and title |
| `read_section` | `GET /api/documents/{document}/sections/{number}` | One section: its number, title and text |
| `get_instructions` | `GET /api/instructions` | Changed: `{queue, claim}`, the two sets of instructions, without the policy wording |
| `start_run` | `POST /api/runs` | Body `{run_id, cap}`. Opens a run |
| `get_latest_run` | `GET /api/runs/latest` | The latest run, or `null` when there is none |
| `get_run` | `GET /api/runs/{run_id}` | A run with its to-do list, summary and `remaining`: the claims it should still work |
| `update_todos` | `PUT /api/runs/{run_id}/todos` | Body `{todos}`. Replaces the run's to-do list |
| `finish_run` | `POST /api/runs/{run_id}/finish` | Body `{summary}`. Records the summary and the finish time |
| `start_claim` | `POST /api/claims/{claim_id}/start` | Changed: body `{thread_id, run_id}`, within the run's cap |
| `fail_claim` | `POST /api/claims/{claim_id}/failure` | Body `{error}`. Puts a failed claim back in the queue, or leaves it for a handler |

Rules the backend enforces:

- A document's sections are its `## ` headings, numbered as in the document. An unknown section returns 404 and an unknown document 422.
- `start_claim` needs a known run (404). Once the run has started `cap` claims, it refuses any other claim with 409 and "Run run-1 has reached its cap of 5 claims". A claim the run already started, back in the queue after a failure, can start again. The count and the start happen in one transaction.
- `cap` is at least 1, and a to-do item needs some content and one of the four statuses (422 for each).
- `fail_claim` needs a claim in progress (409), which also means it has no decision yet. It records the error as a step of kind `error`, adds one to `attempts`, and moves the claim to `waiting`, or to `left_for_handler` on its second failure.
- `remaining` lists the waiting claims the run has already started, then the waiting claims it hasn't, up to the room left under its cap.
- `record_decision` and `pay_claim` keep their rules, so a second decision or a second payment is refused with 409.

### Looking things up

- Seeding stores the claims manual next to the policy wording.
- The claim agent's instructions no longer carry the wording. They tell it to start from the contents of both documents and read what the claim needs. That always means the plan table (wording 1) and how the payout is worked out (wording 10, manual 6). It also means the benefit's own section and the general exclusions, plus the manual's sections on documents, interpretation, repeat claims and meals when they apply.
- Both sets of instructions are written from the wording and the manual. `data/evals/` stays closed.
- The claim page lists what the agent read: the document, number and title of each section, in the order it read them, once each. The list comes from the claim's `read_section` steps, so it needs no new operation.

### Instructions

`backend/instructions.md` becomes `backend/instructions/queue.md` and `backend/instructions/claim.md`.

- **Queue:** list the claims and plan a to-do list with one item per waiting claim within the cap, in an order you choose. Then, one claim at a time, mark its item in progress, hand the claim to `work_claim`, and mark the item from the line you get back: done, left for a handler, or back to do when the claim is back in the queue, to work it again later. Finish with a short summary for the handlers: the counts, the payouts waiting for sign-off, the referrals and the claims left for a handler.
- **Claim:** the pilot's steps, with the lookups in place of the whole wording, then `record_decision`, `pay_claim` and a final reply.

### Model

`deepseek/deepseek-v4.1-flash` with low reasoning effort by default, for both agents. `MODEL_NAME` still overrides it.

### Command line

- `uv run -m agent` works every waiting claim, and `uv run -m agent --cap 5` works at most five. Without `--cap`, the cap is the number of claims waiting when the run starts. When none are waiting, it says so and stops.
- `uv run -m agent CLM-1001` works one claim.
- It prints each claim's line as it comes back, then the summary.

### Dashboard

- **Queue page:** a "Current run" panel above the table, showing when the run started, its cap, the to-do list with a badge on each item, and the summary once the run has finished. Badges: To do in Cerulean, In progress in Marigold, Done in Sea Green, Left for a handler in Raspberry. The panel refreshes every two seconds like the rest of the page, and says "No runs yet." when there is none.
- **Counts:** a fifth count, Left for a handler.
- **Claim page:** a "What the agent read" panel. Steps of kind `error` show as "Failed: " and the error.
- **Instructions page:** "Running the queue" and "Working a claim", read only.

### Tests

Tests never call a model. The agent tests use two stub models: a claim stub that follows a script, and a queue stub that plans from `list_claims`, updates the to-do list and calls `work_claim` from the lines it gets back. Backend tests cover each new rule. The e2e tests stand in for the agent through the API, as in the pilot. The queue page shows the latest run, so every e2e test that opens a run goes in `e2e/agent.spec.ts`, which runs its tests one after another.

### How the criteria are checked

As in the pilot: API calls run against `npm run dev` on a freshly seeded database, and pages are checked with the Playwright MCP server at `http://localhost:5173`. Criteria marked "Live" use the real model through OpenRouter, always after `uv run -m backend.seed`, and on one claim or a run capped at five or fewer.

## Phase 1: The documents by section

Seed the claims manual, and add `list_sections` and `read_section`.

- [x] `uv run -m backend.seed` still prints `Seeded 25 claims, 50 policies, 49 customers and 3 handlers into undercover.db`
- [x] `curl -s localhost:8000/api/documents/policy_wording/sections` returns 12 sections, from `1. Your plan` to `12. Definitions`
- [x] `curl -s localhost:8000/api/documents/claims_manual/sections` returns 14 sections, from `1. Purpose and scope` to `14. Records`
- [x] `curl -s localhost:8000/api/documents/claims_manual/sections/10` returns `Meals without receipts`, with text that includes `$35 per traveler`
- [x] Section 99 of either document returns 404, and the document `handbook` returns 422
- [x] pytest covers the sections of both documents, the 404 and the 422
- [x] The OpenAPI test passes with the new operations
- [x] `grep -rn evals backend agent dashboard/src` finds nothing
- [x] `npm run check` passes

## Phase 2: Runs, the to-do list, the cap and failures

Add the `runs` table, `attempts` and `run_id` on claims, the `left_for_handler` state, `start_run`, `get_latest_run`, `get_run`, `update_todos`, `finish_run` and `fail_claim`, and the cap in `start_claim`. The e2e tests open a run before they start a claim.

- [x] pytest covers every new rule in the design, including each 404, 409 and 422
- [x] On a fresh database, `curl -s localhost:8000/api/runs/latest` returns `null`
- [x] Walked through with curl: `start_run` with `{"run_id": "run-1", "cap": 2}`, then `get_latest_run` returns `run-1` with an empty to-do list, no summary, and `remaining` of `CLM-1001` and `CLM-1002`
- [x] `update_todos` with two items, then `get_run`, returns both in order with their statuses. An item with status `maybe` returns 422
- [x] `start_claim` on `CLM-1001` and `CLM-1002` in `run-1` succeeds. `CLM-1003` returns 409 with "has reached its cap of 2 claims", and `remaining` is empty
- [x] `fail_claim` on `CLM-1001` gives status `waiting`, `attempts` 1 and an `error` step, and `remaining` is `CLM-1001`. Starting it again in `run-1` succeeds despite the cap. A second `fail_claim` gives `left_for_handler` and `attempts` 2
- [x] `fail_claim` on a decided claim and on a waiting claim each return 409
- [x] `finish_run` with a summary, then `get_latest_run`, shows the summary and a finish time
- [x] `curl -s localhost:8000/api/claims` shows `CLM-1001` as `left_for_handler`
- [x] The OpenAPI test passes with the new operations
- [x] `npm run e2e` passes while `npm run dev` is running
- [x] `npm run check` passes

## Phase 3: The instructions and the claim agent

Write `backend/instructions/queue.md` and `backend/instructions/claim.md`, and change `get_instructions` and the instructions page to match. Build the claim agent with its seven tools, `ModelRetryMiddleware` and DeepSeek V4.1 Flash, and `work_claim` with its failure handling. `uv run -m agent CLM-1001` works one claim in a run of one.

- [x] `curl -s localhost:8000/api/instructions` returns `queue` and `claim`. Neither contains `## 10. How we work out your payment`, and `claim` names `list_sections` and `read_section`
- [x] Browser, `/instructions`: "Running the queue" and "Working a claim", with no text box, input or edit button in the snapshot
- [x] A pytest test checks that the claim agent's tools are exactly the seven in the design, each named after a backend operation
- [x] Stub model test: the claim agent's system prompt is `claim` from `get_instructions`
- [x] Stub model test, within the limit: the stub calls `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section` (policy wording, section 3), `record_decision` (approve, 420.00) and `pay_claim` (420.00). The claim is `decided` and paid, its steps are recorded in order, and `work_claim` returns `CLM-1001  approve  $420.00`
- [x] Stub model tests for an approval over the limit, a decline and a referral give the same outcomes as in the pilot
- [x] Stub model test: the model raises an error, then replies on the retry. The claim is decided, with no wait in the test
- [x] Stub model test: the claim agent stops without a decision. The claim is `waiting` with `attempts` 1 and an `error` step, and the line ends `back in the queue`
- [x] Stub model test: the same claim fails again. It is `left_for_handler`, and the line ends `left for a handler`
- [x] Stub model test: `work_claim` on a claim beyond the cap returns the backend's refusal and records no step
- [x] `test_model_name`: the default is `deepseek/deepseek-v4.1-flash`, and `MODEL_NAME` overrides it
- [x] `grep -rn evals backend agent dashboard/src` and `grep -rn "data/" agent` find nothing
- [x] Live: on a fresh database with `npm run dev` running, `uv run -m agent CLM-1001` prints one line for `CLM-1001` with a decision and a payout
- [x] Live: `curl -s localhost:8000/api/claims/CLM-1001/steps` shows calls to `list_sections` and `read_section` with their results, and `CLM-1001` is no longer `in_progress`
- [x] `npm run check` passes

## Phase 4: The queue agent

Build the queue agent with `list_claims`, `update_todos` and `work_claim`, `ModelRetryMiddleware` and the missed-claims check. Record its final reply as the run's summary. Add `--cap` to `uv run -m agent`.

- [ ] A pytest test checks that the queue agent's tools are `list_claims`, `update_todos` and `work_claim`, and that the first two are backend operations
- [ ] Stub model test: the queue agent's system prompt is `queue` from `get_instructions`, and its first message names the cap
- [ ] Stub model test, the whole queue: with three claims waiting, the queue stub plans three to-do items, works each claim through the claim stub and ticks each off, then finishes. Each claim is decided once, the run holds three items marked done and the summary, and the command line prints three lines and the summary
- [ ] Stub model test, the cap: with `--cap 2` and four claims waiting, the run works two. A third `work_claim` is refused by the backend, and the other two claims stay `waiting`
- [ ] Stub model test, a failed claim doesn't stop the run: the claim stub fails on `CLM-1002`, and the claims after it are still decided
- [ ] Stub model test, tried again: the queue stub works `CLM-1002` again after its failure and it is decided. Its to-do item went from in progress back to to do, then to done
- [ ] Stub model test, failing twice: `CLM-1002` fails on both attempts and is `left_for_handler`, its to-do item is left for a handler, and the run finishes
- [ ] Stub model test, the check for missed claims: the queue stub tries to finish after one of two claims. The check adds a message naming the other claim, the stub works it, and the run finishes with nothing remaining
- [ ] Live: on a fresh database with `npm run dev` running, `uv run -m agent --cap 2` prints two lines and a summary
- [ ] Live: `curl -s localhost:8000/api/claims` then shows 2 claims that are not `waiting`, none `in_progress`, and 23 `waiting`. `curl -s localhost:8000/api/runs/latest` shows two items, each done or left for a handler, the summary, and an empty `remaining`
- [ ] `npm run check` passes

## Phase 5: Dashboard: the run, and what the agent read

Add the "Current run" panel to the queue page, the Left for a handler state and count, the "What the agent read" panel and error steps on the claim page.

- [ ] vitest covers the run panel with no run, with an item in each status, and finished with a summary; the Left for a handler badge and count; the sections read, in order and once each; and an error step
- [ ] e2e, the queue page follows a run: the test opens a run and writes three to-do items through the API. Without a reload, the page shows them as To do. After the test updates their statuses and finishes the run, the page shows the new badges and the summary, again without a reload
- [ ] e2e, a claim page: the test starts a claim and records `read_section` steps through the API. The page lists the sections read. After two failures, the page shows "Failed: " with the error, and Left for a handler
- [ ] Browser, `/`: the counts include Left for a handler, and the "Current run" panel is above the table
- [ ] Browser, with `browser_evaluate`: each to-do badge and the Left for a handler badge have the background color from the design
- [ ] Browser: screenshots of the queue and a claim in light and dark mode show rounded panels with no outlines, no one-edge borders and no gradients
- [ ] Browser: `browser_console_messages` shows no errors on any page
- [ ] `npm run check` passes

## Phase 6: The live run and the documents

Run the capped queue with the dashboard open, then bring the product's documents up to date.

- [ ] Live, in the browser: on a fresh database, open `/` and run `uv run -m agent --cap 5`. Snapshots taken during the run show the to-do list filling in, then items moving to In progress and Done
- [ ] Live, in the browser: at the end, the panel shows five items, each Done or Left for a handler, and the summary. The counts show 20 Waiting and none In progress
- [ ] Live, in the browser: each of the five claims' pages shows its steps and a "What the agent read" list
- [ ] `docs/SPEC.md` says decisions follow the policy wording and the claims manual, describes the run, its to-do list and Left for a handler, and no longer lists the manual under "Not for now"
- [ ] `docs/TECH_STACK.md` describes the two agents, their middleware and DeepSeek V4.1 Flash as the default model
- [ ] `docs/STATUS.md` describes what's built, how to run a capped run and one claim, and the live run's results
- [ ] `npm run check` passes

## Not in this plan

- Scoring the agent against the handlers' decisions in `data/evals/`, which stays closed unless asked.
- A run killed partway, such as with Ctrl+C, can still leave its current claim in progress. The brief covers failures inside a run.
- Working several claims at once. The queue agent works one claim at a time.
- Starting a run from the dashboard. Runs start from the command line.
- Sign-in, real payments and messages to customers, as `SPEC.md` says.
