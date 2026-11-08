# Plan: durable state

SIDENOTE: For consistency with the course, please read `labs/week2day3.ipynb` and build the solution in the same style as the lab. Where the lab and this brief differ, follow the brief.

This plan builds `DURABLE.md` on top of the harness, in six phases. Each phase leaves `npm run check` green and is committed before the next one starts.

When it's done, the backend applies UnderCover's payout rules and keeps its records on Supabase. The claim agent is a hand-written LangGraph graph that saves its progress in Supabase after every step. It stops at a payout over the limit and waits for a handler, and a sign-off on the dashboard reaches the agent's own service, which picks the claim back up and pays it. A claim stopped partway carries on from its last step the next time the agent runs, and a stopped run is finished by the next one. Every claim's work is traced in Langfuse, one session per claim and thread.

## Design

### Who does what

| Layer | What it owns |
| --- | --- |
| Backend | The rules: the payout rules, the sign-off limit, no claim decided or paid twice (a repeat counts as done), the run's cap and the two attempts. Our records, on Supabase |
| Harness (the graph and our Python code around it) | The order of the work: model and tools, then paying, waiting for a sign-off, saving after every step, carrying on after a stop |
| Model | The judgment: what to read, the decision, which lines of the claim count towards the payout, and the queue's order and summary |

The graph never applies the limit: it learns from the backend whether a decision needs a sign-off. The backend still refuses a payment over the limit without one, whatever the agent does.

### Where this differs from the lab

The graph follows the lab's shape: a `TypedDict` state with `add_messages`, an `agent` node and LangGraph's `ToolNode` in a loop, edge functions named `after_agent` and `after_tools`, the pause in a node of its own (a resumed node runs again from the top), and the payment in a node of its own. Where the brief or today's product differs:

- The model records its decision with the `record_decision` tool in the backend, as today, rather than in a `decide` node with structured output. The tool returns a `Command` that puts the backend's answer in the state, which is LangGraph's way for a tool to update the state.
- The graph learns whether a payout needs a sign-off from the backend (the claim's status `waiting_for_sign_off`), not by comparing with the limit itself.
- The pay node calls `pay_claim`, which treats a repeat as done, rather than writing its own table with `ON CONFLICT`.
- A claim's thread is a new id for each attempt, recorded on the claim by `start_claim` as today, rather than the claim id: a claim that fails starts afresh on a new thread.
- The backend records the sign-off; the resume value is that record rather than a name typed in.
- The tables go in the `undercover` schema, and each process uses a pool of at most 4 connections rather than the lab's single connection.

### The claim graph

```mermaid
graph TD
    START --> agent
    agent -->|the reply calls tools| tools
    agent -->|the reply calls no tools| END
    tools -->|no decision yet| agent
    tools -->|status waiting_for_sign_off| wait_for_sign_off
    tools -->|approved, status in_progress| pay
    tools -->|declined or referred| END
    wait_for_sign_off --> pay
    pay --> END
```

- **State** (`ClaimState`): `messages` (with `add_messages`), `claim_id`, `model_calls`, `decision` and `status`, the decision and the claim's status as the backend returned them from `record_decision`, and `signed_off_by`.
- **Context** (`ClaimContext`, through `context_schema`): the model and the claim instructions. The nodes read them from `Runtime`, not from closures (`docs/CODE_STANDARDS.md`, rule 9), so the graph is compiled once per process.
- **`agent`**: raises `TooManyModelCalls` if the claim agent has already made 30 model calls. Otherwise it calls the model with the claim tools bound and the claim instructions as the system message, and adds one to `model_calls`. A `RetryPolicy` on the node retries provider errors (`OpenAIError`) 3 times with backoff, in place of `ModelRetryMiddleware`; when the retries run out, the error ends the run and the claim fails as today.
- **`tools`**: `ToolNode` with the claim tools. Its `handle_tool_errors` gives a refusal from the backend (`httpx.HTTPStatusError`) back to the model as the tool's result, in place of `RefusalsAsResults`. `record_decision` returns a `Command` with its tool message, using the tool call id from `ToolRuntime`, and sets `decision` and `status` from the backend's reply. A refused decision sets nothing, so the graph goes back to the agent.
- **`wait_for_sign_off`**: calls `interrupt()` with the claim id and the payout. On resume it gets the sign-off as the backend recorded it and keeps who signed off. Nothing before the interrupt has side effects, so running it twice is harmless.
- **`pay`**: calls `pay_claim` with the decision's payout and sets `status` from the backend's reply.

`model_calls` is saved with the rest of the state, so the limit of 30 holds across a restart. LangGraph's own recursion limit is 10,007 steps by default (`DEFAULT_RECURSION_LIMIT` in `langgraph/_internal/_config.py`), so `model_calls` is the real limit. When the model stops without a decision, `work_claim` sends the claim back to the queue, as today; when it reaches 30 calls, the line says `failed: TooManyModelCalls: ...`.

`work_claim` still records every message the graph streams as a step on the claim (`tool_call`, `tool_result`, `message`). Every stream runs with `durability="sync"`, so each step is saved before the next one starts. The model's work ends with its decision: there is no final reply.

### Saving progress

- With `DATABASE_URL` in the environment, the claim graph uses LangGraph's `PostgresSaver` over a `psycopg_pool.ConnectionPool` (`uv add psycopg-pool`) of at least 1 and at most 4 connections, with the lab's settings (`autocommit=True`, `prepare_threshold=0`, `row_factory=dict_row`) and `options="-c search_path=undercover"`, so its tables sit in the `undercover` schema beside ours. `setup()` runs once per process.
- Without it, one `InMemorySaver` is shared by every graph in the process: the tests, and a setup on SQLite, where progress doesn't outlive the process.
- The claim graph's thread is the claim's `thread_id`. The queue agent stays on `create_agent` with no checkpointer.

### Claim states

The states and labels stay the same. What moves a claim between them changes in two places, marked "changed":

| From | What happens | To |
| --- | --- | --- |
| `waiting` | `start_claim` | `in_progress` |
| `in_progress` | an approval within the limit | `in_progress` until it is paid (changed: was `decided`) |
| `in_progress` | an approval over the limit | `waiting_for_sign_off` |
| `in_progress` | a decline or a referral | `decided` |
| `waiting_for_sign_off` | a sign-off | `in_progress` (changed: was `decided`, and the sign-off paid) |
| `in_progress`, approved | `pay_claim` | `decided` |
| `in_progress`, no decision | `fail_claim` | `waiting`, or `left_for_handler` the second time |

`in_progress` now means the agent still has work to do on the claim. That is the brief's "between the sign-off and the payment, the claim shows as in progress", and it gives the next run one list to carry on: the claims in progress, including one stopped between its decision and its payment.

### API

Every operation keeps the rules in `docs/TECH_STACK.md`: an `operation_id`, a one-line docstring and no optional inputs.

| Operation | Route | What changes |
| --- | --- | --- |
| `calculate_payout` | `POST /api/policies/{policy_id}/payout` | New. Body `{benefit, lines, paid_by_others}`, each line `{description, amount, quantity, kind, nights, hours}`, every field required. Returns `{calculation, payout, needs_sign_off}` and records nothing |
| `record_decision` | `POST /api/claims/{claim_id}/decision` | An approval within the limit stays in progress until paid. The same decision and payout again returns the claim and records nothing; a different decision on a decided claim is refused with 409 |
| `pay_claim` | `POST /api/claims/{claim_id}/payment` | A payout over the limit needs a sign-off (403 otherwise, as today). The payment records who signed off and when, and moves the claim to `decided`. A repeat of the same amount returns the claim and records nothing |
| `sign_off_claim` | `POST /api/claims/{claim_id}/sign-off` | Records the handler and the time on the decision and moves the claim to `in_progress`. It no longer pays. Once saved, the backend tells the agent's service |
| `fail_claim` | `POST /api/claims/{claim_id}/failure` | Refuses a claim that has a decision (409), since starting it afresh could decide it twice |
| `get_claim` | `GET /api/claims/{claim_id}` | The decision gains `signed_off_by` and `signed_off_at`, and the payment gains `signed_off_at` |

### The payout rules

- `backend/payout_rules.py`: the rules from `labs/week2day1_payout.py`, as pure functions of a policy, the plans and the approval limit. It reads nothing from `data/`: seeding stores `plans.json` in the settings table, like the documents, and the approval limit is `payout_approval_limit` from `company.json`, already there.
- `backend/payouts.py`: the router with `calculate_payout`. An unknown policy returns 404, and a line with an unknown kind or a missing field returns 422.
- The claim agent's tool `calculate_payout(policy_id, benefit, lines, paid_by_others)` calls it, as in the lab. `Line` and `Benefit` go in `agent/api.py` beside `Todo`, with the lab's field descriptions, which become the tool's schema.
- The lab's file stays in `labs/` as it is.

### Tracing in Langfuse

- Every run of the claim graph gets Langfuse's `CallbackHandler` in its config, with `metadata={"langfuse_session_id": "<claim id>-<thread id>"}`, such as `CLM-1003-6f1c…`. The first run, the run after a sign-off and a run that carries on after a stop all land in the same session, one trace each.
- Langfuse sets the session only on a root run (`if parent_run_id is None` in its `CallbackHandler`). In a queue run, the claim graph runs inside the queue agent's `work_claim` tool, so LangChain would make it a child of the queue agent's run, with no session. The harness therefore runs the claim graph in a fresh `contextvars.Context`, so it is always a root run.
- Tracing is on only when `LANGFUSE_PUBLIC_KEY` is in the environment, so the tests send nothing. The queue agent isn't traced.

### Where `.env` is read

Today `agent/harness.py` loads `.env` when it is imported, so every test that imports it sees `DATABASE_URL` and the Langfuse keys. From now on only the entry points read it:

- `npm run dev` passes it with `uv run --env-file .env` to the backend and the agent's service.
- `npm run seed` reseeds the database `npm run dev` uses (`uv run --env-file .env -m backend.seed`). Plain `uv run -m backend.seed`, which the end-to-end tests run, seeds SQLite, so `npm run e2e` can never wipe Supabase.
- `uv run -m agent` loads it in `agent/__main__.py`, under `if __name__ == "__main__"`, so tests that call `main()` don't.
- The tests remove `DATABASE_URL` from their environment, so one set in the shell can't send them to Postgres.

### The database

- SQLAlchemy Core (`uv add sqlalchemy`). `backend/tables.py` holds the `MetaData` and the tables. `backend/db.py` holds the engine, the `get_db` dependency, `now()` and `setting()`. Each query is written once with `select`, `insert` and `update`, for SQLite and Postgres.
- With `DATABASE_URL`, the engine is Postgres through psycopg 3 (SQLAlchemy 2.1's default driver), with `connect_args={"options": "-c search_path=undercover"}`, `pool_size=4` and `max_overflow=0`. Without it, SQLite at `UNDERCOVER_DB` or `undercover.db`, as today.
- JSON columns use `sa.JSON` in place of `encode` and `decode`, and `can_approve_over_limit` becomes a `Boolean`.
- Each write operation runs in one transaction (`with db.begin()`), committed before it returns, so before any background task runs. `start_claim` reads the run with `with_for_update()`, so on Postgres the cap check and the start stay one step.
- `runs` gets `run_no`, an integer key that orders the runs, because `get_latest_run` used SQLite's `rowid`, which Postgres doesn't have.
- `decisions` gains `signed_off_by` and `signed_off_at`, and `payments` gains `signed_off_at`.
- On startup the backend seeds the database when it has no `claims` table: a missing SQLite file, or a new Supabase schema.
- Seeding runs `CREATE SCHEMA IF NOT EXISTS undercover` on Postgres, then `drop_all`, `create_all` and the inserts. The checkpointer's tables aren't in our `MetaData`, so reseeding leaves them; their old threads are never looked up again, since every claim starts with no thread.

### Connections to Supabase

| Process | Pool | At most |
| --- | --- | --- |
| The backend | SQLAlchemy | 4 |
| The agent's service | the checkpointer's | 4 |
| `uv run -m agent` | the checkpointer's | 4 |

That makes 12, under the free plan's 15. Supabase's `pg_net` keeps one more `postgres` connection of its own open.

### The agent's service

- `agent/service.py`: a FastAPI app, the agent's entry point beside the command line. `npm run dev` starts it on port 8002 as `dev:agent`, next to the backend and the dashboard.
- One operation, `resume_claim`, `POST /claims/{claim_id}/resume`: "Pick a claim back up after a handler's sign-off." It returns 409 for a claim that isn't in progress. Otherwise it answers 202 at once and carries the claim on in a FastAPI background task, logging the line.
- It never looks for other claims to carry on. Only `uv run -m agent` does that.
- `backend/agent_service.py`: the backend's one module for the agent's service, with its address (`UNDERCOVER_AGENT`, or `http://127.0.0.1:8002`) and `resume_claim`. `sign_off_claim` adds the call as a background task, which runs after the sign-off is committed and the response sent. If the service can't be reached, the backend logs a warning and the sign-off stands.

### Carrying on

`claim.carry_on(claim_id)` picks up a claim in progress on its thread, without a new attempt:

- Waiting at `wait_for_sign_off`: it resumes with `Command(resume=<the sign-off on the claim's decision>)`.
- Nothing saved on the thread (its snapshot has no `created_at`), because the agent was stopped before its first step was saved, and no decision: it starts the graph from the beginning on the same thread.
- Otherwise it resumes from the last saved step (`stream(None, ...)`). A graph that had already finished without a decision does nothing more.

`work_claim` and `carry_on` share one function that runs the graph and reports in a line from the backend's record, as `work_claim` does today:

- A claim still in progress with no decision is failed with `fail_claim`: back in the queue, or left for a handler. It starts afresh next time, on a new thread.
- A claim with a decision is never failed. An approval whose payment failed stays in progress, gets the `not paid` line, and the next run carries it on to the payment.

`queue.catch_up()` runs at the start of every `uv run -m agent`, before the work asked for:

1. If the latest run never finished, because it was stopped, it is finished with the summary "The run stopped before it finished." Its conversation and to-do list aren't resumed.
2. Every claim in progress, stopped or signed off while the agent was away, is carried on, and its line printed. These claims don't count towards the new run's cap.

Then the command does what it was asked: a new run with its cap, or the named claim. With no claim waiting, it still catches up, then prints "No claims are waiting."

### Instructions

- **Claim:** the goal and the rules stay. For an approval, the agent works out the payout with `calculate_payout` from the lines it judges covered, and records the payout it returns. Which lines are covered and what counts as one item are its judgment. Recording the decision ends its work, so the decision's reason carries the explanation: the system pays an approval, after a handler's sign-off when the payout is over the limit. `pay_claim` and the final reply go.
- **Queue:** no change expected. Its lines are the same as today.

### Dashboard

- `api.ts`: `Decision` gains `signed_off_by` and `signed_off_at`, and `Payment` gains `signed_off_at`.
- The decision panel, once signed off and not yet paid: "Signed off by Dana Whitfield on Nov 8, 2026, 9:05 PM. The agent is paying it." Once paid: "Paid $1,350.00, signed off by Dana Whitfield on Nov 8, 2026, 9:05 PM".
- The sign-off form is unchanged. After a sign-off the claim shows In progress until it is paid.

### Tests

- Tests never call a model or reach the network. The agent tests keep their stub models and run the backend in process through `BackendTransport`. In the same way, the backend reaches the agent's service in process through a transport into the service's app.
- A stop is the stub model raising `KeyboardInterrupt` at a chosen call, as Ctrl-C would. The harness doesn't catch it, so the claim is left as a crash leaves it.
- The tracing tests put a recording callback handler in place of Langfuse's.
- The end-to-end backend gets `UNDERCOVER_AGENT=http://127.0.0.1:8003`. `e2e/agent.spec.ts` starts a stand-in for the agent's service on port 8003, a Node `http` server that records the requests it gets, so the tests never reach the service `npm run dev` starts.

### How the criteria are checked

API calls run against `npm run dev`, on SQLite in Phase 1 after `uv run -m backend.seed`, and on Supabase from Phase 2 after `npm run seed`. Pages are checked with the Playwright MCP server at `http://localhost:5173`, Supabase's tables and connections with the Supabase MCP server (read-only), and Langfuse through its v2 observations API (`get_client().api.observations.get_many(session_id=...)`; the legacy sessions endpoint is closed to new Langfuse organizations). "With `.env` moved away" means `.env` renamed for the run and put back after. Criteria marked "Live" use the real model through OpenRouter, always after a reseed, on one claim or a run capped at five or fewer.

## Phase 1: The payout rules and tracing

Seed `plans.json`, add the payout rules and `calculate_payout` to the backend, and give the claim agent its `calculate_payout` tool (it keeps `pay_claim` until Phase 3). Trace the claim agent in Langfuse as a root run. Read `.env` only in the entry points.

- [x] pytest covers the payout rules: the per-item limit, electronics with and without Electronics Plus, cash up to $100 in all, a hotel per room per night, meals without receipts, what others paid, the deductible, the benefit maximum and the trip cost, and nothing left to pay
- [x] pytest: `needs_sign_off` follows `payout_approval_limit` in the settings: the same claim needs a sign-off when the setting is lowered below its payout
- [x] `curl -s -X POST localhost:8000/api/policies/POL-2002/payout` with a hard-shell suitcase at $239.99, three T-shirts at $74.97 (quantity 3) and $100 paid by others returns a payout of 164.96, with the deductible of $50 in the calculation, and `needs_sign_off` false
- [x] An unknown policy returns 404. A line of kind `jewels`, or a line without `quantity`, returns 422
- [x] `grep -rn data/ backend/payout_rules.py` finds nothing
- [x] The OpenAPI test passes with `calculate_payout`
- [x] A pytest test checks that the claim agent's tools are the eight of this phase, each named after a backend operation, `calculate_payout` among them
- [x] Stub model test: the stub calls `calculate_payout` and then records the payout it returned. The `tool_result` step holds the backend's calculation
- [x] `curl -s localhost:8000/api/instructions` shows `claim` naming `calculate_payout`
- [x] Stub model test: working `CLM-1001` is one root run with the session id `CLM-1001-<its thread id>`
- [x] Stub model test: in a queue run with two claims, each claim's run is a root run in its own claim's session, not a child of the queue agent's run
- [x] pytest: no Langfuse handler is added when `LANGFUSE_PUBLIC_KEY` isn't set
- [x] `grep -rn load_dotenv agent backend` finds only `agent/__main__.py`
- [x] Live: after a reseed, `uv run -m agent CLM-1005` prints an approval, and its steps show `calculate_payout` with the payout it then recorded
- [x] Live: through Langfuse's API, the session `CLM-1005-<its thread id>` has a trace with the model calls and the `calculate_payout` call
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 2: Our records on Supabase

Move the backend to SQLAlchemy Core, on Supabase when `DATABASE_URL` is set and on SQLite otherwise. Add `npm run seed`, and have `npm run dev` pass `.env` to the backend.

- [x] Every existing pytest test passes on SQLite, and `grep -rn "sqlite3\|rowid" backend agent` finds nothing
- [x] `DATABASE_URL=postgresql://nobody:x@127.0.0.1:1/none uv run pytest -q` passes: the tests remove it and never connect
- [x] pytest: two runs opened in the same second; `get_latest_run` returns the second
- [x] `uv run -m backend.seed` still prints `Seeded 25 claims, 50 policies, 49 customers and 3 handlers into undercover.db`
- [x] `npm run seed` prints the same counts into the `undercover` schema, and running it a second time works too
- [x] Supabase MCP: `list_tables` shows `claims`, `customers`, `decisions`, `handlers`, `payments`, `policies`, `runs`, `settings` and `steps` in `undercover`, none of them in `public`, and `select count(*) from undercover.claims` returns 25
- [x] With `undercover.db` deleted, `npm run dev` doesn't create it, and `curl -s localhost:8000/api/claims` returns 25 waiting claims
- [x] Walked through with curl on Supabase: `start_run` with a cap of 1, `start_claim` on `CLM-1001`, `record_step`, `record_decision` and `pay_claim` give the same responses as on SQLite, and `start_claim` on `CLM-1002` returns 409 for the cap
- [x] `npm run e2e` passes while `npm run dev` runs, and Supabase MCP shows the same claims in `undercover.claims` before and after
- [x] Supabase MCP, while `npm run dev` runs, the queue page is open and no agent is running: `select count(*) from pg_stat_activity where usename = 'postgres'` is at most 5, the backend's 4 and `pg_net`'s 1
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 3: The claim agent as a graph

Build the claim graph with its state, nodes and edges, `record_decision`'s `Command`, the retries, refusals as results and `TooManyModelCalls`. Save its progress with the Postgres checkpointer, or in memory without `DATABASE_URL`. The claim agent loses `pay_claim`, and the graph pays. In the backend, an approval within the limit stays in progress until paid, a repeat of a decision or payment counts as done, and `fail_claim` refuses a claim with a decision. The sign-off still pays in this phase, which leaves a paused thread behind; nothing picks it up yet.

- [x] A pytest test checks that the claim agent's tools are `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `calculate_payout` and `record_decision`
- [x] A pytest test checks the graph's nodes, `agent`, `tools`, `wait_for_sign_off` and `pay`, and its edges against the design
- [x] Stub model test, within the limit: the stub reads the claim, works out the payout and records an approval of $420.00. The graph pays it once, without another model call, the claim is `decided`, no step calls `pay_claim`, and `work_claim` returns `CLM-1001  approve  $420.00`
- [x] Stub model test, over the limit: an approval of $3,750.00 on `CLM-1003` leaves the claim `waiting_for_sign_off` and unpaid. `get_state` shows `next` as `("wait_for_sign_off",)` with one interrupt holding the claim id and the payout, and the line ends `waiting for sign-off`
- [x] Stub model test: with the limit in the settings raised to $5,000, the same approval is paid straight away, since the graph follows the backend
- [x] Stub model tests: a decline and a referral are `decided`, with no payment and no `pay` step in the state history
- [x] Stub model test: an approval with a payout of 0 comes back to the model as the backend's 422, the graph goes back to the agent, and the stub's next, valid decision is paid
- [x] Stub model test: the model times out, then replies on the retry. The claim is decided, with no wait in the test
- [x] Stub model test: the stub never stops calling tools. The graph stops after 30 model calls, the line says `failed: TooManyModelCalls`, and the claim is back in the queue
- [x] Stub model tests, as today: no decision sends the claim back to the queue, a second failure leaves it for a handler, and a claim beyond the cap gets the backend's refusal with no step
- [x] Stub model test: when paying fails, the claim stays `in_progress` with its decision and no `error` step, and the line ends `not paid`
- [x] Backend pytest: an approval within the limit is `in_progress` until paid, then `decided`; the same decision twice returns the claim with one decision recorded; a different one returns 409; the same payment twice returns the claim with one payment; `fail_claim` on a claim with a decision returns 409 and changes nothing; a payout over the limit without a sign-off is still refused with 403
- [x] A test checks that every run of the claim graph passes `durability="sync"`
- [x] pytest: without `DATABASE_URL`, every graph in the process shares one `InMemorySaver`
- [x] `curl -s localhost:8000/api/instructions | grep -c pay_claim` prints 0
- [x] e2e: in the test of the agent at work, an approval within the limit stays In progress until the test pays it, then shows Decided
- [x] Live, on Supabase after `npm run seed`: `uv run -m agent CLM-1005` prints its line and the claim is paid. Supabase MCP shows `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` and `checkpoint_migrations` in `undercover` and not in `public`, and rows in `undercover.checkpoints` for the claim's `thread_id`
- [x] Live: after `npm run seed`, `uv run -m agent CLM-1003` prints a line ending `waiting for sign-off`, and Supabase MCP shows a write on the channel `__interrupt__` in `undercover.checkpoint_writes` for its thread
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 4: A sign-off picks the claim back up

A sign-off records who and when on the decision, and the payment copies them. Build the agent's service and `carry_on` for a claim waiting at its sign-off, and have the backend call the service after a sign-off. `npm run dev` starts the service. Show the sign-off on the dashboard.

- [x] Backend pytest: a sign-off records the handler's name and the time on the decision, moves the claim to `in_progress` and pays nothing. A second sign-off returns 409, an unknown handler 404 and a handler who can't sign off 403. `pay_claim` then pays with `signed_off_by` and `signed_off_at`, and the claim is `decided`
- [x] Backend pytest: after a sign-off, the agent's service gets one `resume_claim` for the claim, and the sign-off is already saved when it does: the recorder in place of the service reads the claim at that moment and finds it
- [x] Backend pytest: when the service can't be reached, the sign-off still returns 200 and stands, and a warning is logged
- [x] pytest, the resume: the stub works `CLM-1003` to the pause. A sign-off through the backend reaches the service in process, which carries the claim on: it is `decided` and paid $3,750.00 once, with the handler and the time, on the same thread, with `attempts` unchanged and no model call after the sign-off. The carry-on is a root run in the claim's session
- [x] pytest: a second `resume_claim` returns 409, and the claim still has one payment
- [x] pytest: `resume_claim` on a claim waiting for sign-off returns 409 and changes nothing
- [x] The OpenAPI rules test covers the agent's service too
- [x] `grep -rn "UNDERCOVER_AGENT\|8002" backend --include=*.py` finds them only in `backend/agent_service.py`
- [x] vitest: the decision panel signed off and not yet paid, and paid after a sign-off, each with the handler and the time
- [x] e2e: the test signs off `CLM-1020` on the dashboard. The page shows In progress and "Signed off by Dana Whitfield", and the stand-in on port 8003 got `POST /claims/CLM-1020/resume`. After the test pays through the API, as the agent would, the page shows "Paid $1,350.00, signed off by Dana Whitfield on" and the time, without a reload
- [x] With `npm run dev` running, the backend answers on 8000, the dashboard on 5173, and `curl -s -X POST localhost:8002/claims/CLM-1001/resume` returns 409 for a waiting claim. Stopping `npm run dev` stops all three
- [x] Browser: screenshots of a signed-off claim waiting for its payment, in light and dark mode, show rounded panels with no outlines, no one-edge borders and no gradients, and `browser_console_messages` shows no errors
- [x] Live, on Supabase after `npm run seed`: `uv run -m agent CLM-1003` waits for a sign-off. Browser: on `/claims/CLM-1003`, sign off as Dana Whitfield. Within five seconds (`browser_wait_for`) the page shows Decided and "Paid", signed off by Dana Whitfield with the time, and the service logs the line
- [x] Live: through Langfuse's API, `CLM-1003`'s session has two traces, one from before the sign-off and one from after
- [x] `npm run check` passes, and passes with `.env` moved away

## Phase 5: Work survives a restart

Complete `carry_on` for a claim stopped partway, and add `queue.catch_up()` at the start of every `uv run -m agent`: finish a stopped run, then carry on every claim in progress.

- [ ] Stub model test: the stub reads the claim and its policy, then raises `KeyboardInterrupt`. The claim is `in_progress` on its thread. With a new stub, `carry_on` decides it: same thread, `attempts` 0, one decision, the new stub's first prompt holds the two earlier tool results, and the earlier steps aren't recorded twice
- [ ] Stub model test: stopped just after the backend records the decision, the claim carries on with the same decision, which the backend treats as done, and is paid once
- [ ] Stub model test: stopped just after the backend records the payment, the claim carries on, the `pay` step runs again, and there is still one payment
- [ ] Stub model test: a claim in progress with nothing saved on its thread starts from the beginning on that thread, with `attempts` unchanged
- [ ] Stub model test: 20 model calls before the stop and an endless loop of tool calls after it stop at 30 calls in all
- [ ] Stub model test: a claim that fails with an error while carried on goes back in the queue, and its next attempt starts afresh on a new thread with `attempts` 1
- [ ] Stub model test: with one claim stopped partway and one signed off while the service was away, the next `uv run -m agent --cap 1` carries both on and prints their lines before the queue agent starts, and then works one more claim: neither counts towards the cap
- [ ] Stub model test: when the latest run never finished, the next `uv run -m agent` finishes it with "The run stopped before it finished." and opens a new run, which becomes the latest
- [ ] Stub model test: with nothing waiting, `uv run -m agent` still carries on a claim in progress, then prints "No claims are waiting."
- [ ] Live, on Supabase after `npm run seed`: start `uv run -m agent --cap 1` and stop it with Ctrl-C once its claim has at least four steps. Running `uv run -m agent --cap 1` again prints that claim's line first. The claim has the same `thread_id`, `attempts` 0 and one decision, with no `error` step. The stopped run shows "The run stopped before it finished."
- [ ] Live: after `npm run seed`, with `npm run dev:backend` and `npm run dev:dashboard` running but not the agent's service, `uv run -m agent CLM-1003` waits for a sign-off. Signing off on the dashboard leaves it In progress and the backend logs a warning. `uv run -m agent --cap 1` then pays it first, with the sign-off on the payment
- [ ] `npm run check` passes, and passes with `.env` moved away

## Phase 6: The live run and the documents

Run the capped queue on Supabase with the dashboard open, then bring the product's documents up to date.

- [ ] Live, on Supabase after `npm run seed`: `uv run -m agent --cap 5` works five claims, printing five lines and a summary
- [ ] Live, in the browser: a claim over the limit waits for a sign-off. Signed off on the dashboard, it shows as paid within five seconds, with the handler and the time
- [ ] Live: during the run and the sign-off, Supabase MCP, checked several times, never shows more than 12 connections in `pg_stat_activity` whose user is `postgres`
- [ ] Live: through Langfuse's API, the held claim's session has traces from before and after the sign-off
- [ ] Live: afterwards the queue shows 20 Waiting and none In progress
- [ ] `docs/SPEC.md`'s section on running the queue describes the pause for a sign-off, picking the claim back up after it, carrying on after a stop without a new attempt, and nothing decided or paid twice. Its Rules are unchanged
- [ ] `docs/TECH_STACK.md` describes the backend on SQLAlchemy Core with Supabase and SQLite in the tests, the claim graph with the Postgres checkpointer and `durability="sync"`, the payout tool, Langfuse, and the agent's service with `UNDERCOVER_AGENT`
- [ ] `docs/PROCESS.md` says `npm run dev` starts the backend, the agent's service and the dashboard with `.env`, `npm run seed` reseeds Supabase, and the tests need no network
- [ ] `docs/CODE_STANDARDS.md` says the agent has four parts, the service being the fourth, that the claim graph's nodes take the place of the middleware in `harness.py`, and that the backend reaches the agent's service only through `backend/agent_service.py`
- [ ] `docs/STATUS.md` describes what's built, how to seed, run and sign off, and the live run's results
- [ ] `npm run check` passes, and passes with `.env` moved away

## Not in this plan

- Rejecting a held payout, which comes later. The graph keeps the agent's whole conversation at the pause, so a handler's note can go back to it then.
- Saving the queue agent's progress. A stopped run is finished by the next run and its claims are carried on, but its conversation and to-do list aren't resumed.
- The agent's service catching up when it starts. Only `uv run -m agent` carries on claims; the service picks up the sign-offs it is told about.
- Telling a stopped claim from one another process is working at that moment. Don't start a run while a single claim is being worked, or in the second the service takes to pay a signed-off claim. If both pick it up, the backend still pays it once, but its steps could be recorded twice.
- Without `DATABASE_URL`, progress lives in one process's memory: the service can't pick up a claim paused by `uv run -m agent`.
- Clearing old checkpoints. Reseeding leaves the checkpointer's tables, and a reseeded claim always gets a new thread.
- Tracing the queue agent.
- Scoring the agent against `data/evals/`, which stays closed.
